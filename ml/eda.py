"""Analyse exploratoire de la base REES46 (graphiques Matplotlib).

Usage : python ml/eda.py
Les figures sont enregistrées dans docs/figures/ et un résumé dans
ml/artifacts/eda_summary.json.
"""

import json

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import matplotlib.ticker as mtick

from common import ARTIFACTS, FIGURES, connect, query

import os

SAMPLE = float(os.getenv("QM_SAMPLE_PERCENT", "2"))
GREEN = "#0B4D2C"
LIGHT = "#7FB89A"
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(FIGURES / name, dpi=150)
    plt.close(fig)
    print("  figure :", name)


def money(x, _):
    return f"{x/1e6:.0f} M$" if abs(x) >= 1e6 else f"{x/1e3:.0f} k$"


def main():
    FIGURES.mkdir(parents=True, exist_ok=True)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    conn = connect()
    summary = {}

    print("1/6 Ventes par jour")
    daily = query(conn, """
        SELECT sale_date, SUM(revenue)::float AS revenue, SUM(n_purchases)::bigint AS purchases,
               SUM(n_views)::bigint AS views, SUM(n_carts)::bigint AS carts
        FROM daily_sales GROUP BY sale_date ORDER BY sale_date""")
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(daily["sale_date"], daily["revenue"], color=GREEN, lw=2)
    ax.yaxis.set_major_formatter(mtick.FuncFormatter(money))
    best = daily.loc[daily["revenue"].idxmax()]
    ax.annotate(f"Pic : {best['sale_date']} ({best['revenue']/1e6:.1f} M$)",
                (best["sale_date"], best["revenue"]), xytext=(-170, -10), textcoords="offset points",
                arrowprops=dict(arrowstyle="->", color="#555555"))
    ax.set_title("Chiffre d'affaires par jour (octobre - novembre 2019)")
    ax.set_ylabel("Chiffre d'affaires")
    save(fig, "eda_ventes_par_jour.png")
    summary["revenue_total"] = float(daily["revenue"].sum())
    summary["best_day"] = str(best["sale_date"])
    summary["best_day_revenue"] = float(best["revenue"])

    print("2/6 Entonnoir")
    views, carts, purchases = (int(daily[c].sum()) for c in ["views", "carts", "purchases"])
    fig, ax = plt.subplots(figsize=(7, 3.2))
    stages = ["Vues", "Ajouts au panier", "Achats"]
    values = [views, carts, purchases]
    ax.barh(stages[::-1], values[::-1], color=[GREEN, "#3F7F5C", LIGHT][::-1])
    ax.set_xscale("log")
    for i, v in enumerate(values[::-1]):
        ax.text(v, i, f"  {v:,}".replace(",", " "), va="center")
    ax.set_title("Entonnoir de conversion (échelle logarithmique)")
    save(fig, "eda_entonnoir.png")
    summary["funnel"] = {"views": views, "carts": carts, "purchases": purchases,
                         "view_to_purchase_pct": round(100 * purchases / views, 2)}

    print("3/6 Top marques")
    brands = query(conn, """
        SELECT b.brand_name, SUM(d.revenue)::float AS revenue
        FROM daily_sales d JOIN brands b ON b.brand_id = d.brand_id
        GROUP BY b.brand_name ORDER BY revenue DESC LIMIT 10""")
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.barh(brands["brand_name"][::-1], brands["revenue"][::-1], color=GREEN)
    ax.xaxis.set_major_formatter(mtick.FuncFormatter(money))
    ax.set_title("Top 10 des marques par chiffre d'affaires")
    save(fig, "eda_top_marques.png")
    summary["top_brands"] = brands.head(5).to_dict("records")

    print("4/6 Familles de produits")
    fam = query(conn, """
        SELECT COALESCE(c.level1, 'inconnue') AS family, SUM(d.revenue)::float AS revenue
        FROM daily_sales d LEFT JOIN categories c ON c.category_id = d.category_id
        GROUP BY 1 ORDER BY revenue DESC LIMIT 10""")
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.barh(fam["family"][::-1], fam["revenue"][::-1], color="#3F7F5C")
    ax.xaxis.set_major_formatter(mtick.FuncFormatter(money))
    ax.set_title("Chiffre d'affaires par famille de produits")
    save(fig, "eda_familles.png")
    summary["top_families"] = fam.head(5).to_dict("records")

    print("5/6 Activité par heure (échantillon de sessions)")
    hours = query(conn, f"""
        SELECT EXTRACT(HOUR FROM started_at)::int AS hour, COUNT(*) AS sessions,
               AVG(has_purchase::int)::float AS conversion
        FROM sessions TABLESAMPLE SYSTEM ({SAMPLE}) GROUP BY 1 ORDER BY 1""")
    fig, ax = plt.subplots(figsize=(9, 3.6))
    ax.bar(hours["hour"], hours["sessions"], color=LIGHT, label="Sessions (échantillon 2 %)")
    ax2 = ax.twinx()
    ax2.plot(hours["hour"], 100 * hours["conversion"], color=GREEN, lw=2, marker="o", ms=3, label="Taux de conversion")
    ax2.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=1))
    ax.set_xlabel("Heure de début de la session (UTC)")
    ax.set_title("Sessions et taux de conversion par heure")
    ax.legend(loc="upper left"); ax2.legend(loc="upper right")
    save(fig, "eda_heures.png")

    print("6/6 Clients (échantillon)")
    users = query(conn, f"""
        SELECT frequency, monetary::float AS monetary, n_sessions
        FROM user_features TABLESAMPLE SYSTEM ({SAMPLE * 2.5})""")
    buyers = users[users["frequency"] > 0]
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6))
    axes[0].hist(users["n_sessions"].clip(upper=30), bins=30, color=LIGHT)
    axes[0].set_title("Visites par client (plafonné à 30)")
    axes[0].set_yscale("log")
    axes[1].hist(buyers["monetary"].clip(upper=3000), bins=40, color=GREEN)
    axes[1].set_title("Montant dépensé par client acheteur ($)")
    save(fig, "eda_clients.png")
    summary["buyer_share_pct"] = round(100 * len(buyers) / max(len(users), 1), 2)
    summary["median_spent_buyers"] = float(buyers["monetary"].median()) if len(buyers) else 0.0

    (ARTIFACTS / "eda_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print("Résumé :", ARTIFACTS / "eda_summary.json")


if __name__ == "__main__":
    main()
