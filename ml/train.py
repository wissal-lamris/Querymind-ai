"""Entraînement et comparaison des modèles de prédiction (modules B et C).

Usage : python ml/train.py

1. Classification : une session va-t-elle se terminer par un achat ?
   4 modèles comparés sur un échantillon de sessions.
2. Régression : chiffre d'affaires journalier par famille de produits.
   4 modèles comparés sur les 14 derniers jours.

Sorties : ml/artifacts/ (modèles, métriques, historique) et docs/figures/.
"""

import json
import time

import joblib
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor, RandomForestClassifier, RandomForestRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (accuracy_score, confusion_matrix, f1_score, mean_absolute_error, mean_squared_error,
                             precision_score, r2_score, recall_score, roc_auc_score, roc_curve)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor

from common import ARTIFACTS, FIGURES, connect, query
from features import SESSION_FEATURES, forecast_feature_columns, forecast_rows

GREEN, MID, LIGHT, GREY = "#0B4D2C", "#3F7F5C", "#7FB89A", "#B8B8B8"
COLORS = [GREEN, MID, LIGHT, GREY]
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
SAMPLE_PERCENT = float(__import__("os").getenv("QM_SAMPLE_PERCENT", "2"))  # pourcentage de sessions (environ 460 000)
TEST_DAYS = 14
TOP_FAMILIES = 8


def save(fig, name):
    fig.tight_layout()
    fig.savefig(FIGURES / name, dpi=150)
    plt.close(fig)
    print("  figure :", name)


# ======================================================================
# 1. CLASSIFICATION : ACHAT EN SESSION
# ======================================================================

def train_classification(conn):
    print("Classification : chargement de l'échantillon de sessions…")
    df = query(conn, f"""
        SELECT n_views, n_carts,
               EXTRACT(HOUR FROM started_at) AS start_hour,
               (EXTRACT(ISODOW FROM started_at) - 1) AS start_dow,
               has_purchase
        FROM sessions TABLESAMPLE SYSTEM ({SAMPLE_PERCENT}) REPEATABLE (42)
        WHERE n_views > 0""")
    # On ne garde que les sessions avec au moins une vue : une session sans vue
    # ni panier ne contient que des achats (sa réponse serait connue d'avance).
    df = df.astype({"n_views": float, "n_carts": float, "start_hour": float, "start_dow": float})
    df["is_weekend"] = (df["start_dow"] >= 5).astype(float)
    y = df["has_purchase"].astype(int)
    X = df[SESSION_FEATURES]
    print(f"  {len(df):,} sessions, {100*y.mean():.2f} % avec achat".replace(",", " "))

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)

    # taux d'achat réellement observés, pour vérifier les probabilités du modèle
    def rate(mask):
        return round(float(y[mask].mean()), 4) if mask.any() else None

    empirical = {"with_cart": rate(df["n_carts"] > 0), "without_cart": rate(df["n_carts"] == 0)}
    print(f"  taux réel d'achat : avec panier {empirical['with_cart']}, sans panier {empirical['without_cart']}")

    models = {
        "Régression logistique": make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=1000)),
        "Arbre de décision": DecisionTreeClassifier(max_depth=8, min_samples_leaf=50, class_weight="balanced", random_state=42),
        "Forêt aléatoire": RandomForestClassifier(n_estimators=100, max_depth=12, min_samples_leaf=20, class_weight="balanced", n_jobs=-1, random_state=42),
        "Gradient boosting": HistGradientBoostingClassifier(max_iter=200, learning_rate=0.1, class_weight="balanced", random_state=42),
    }

    results, fitted, rocs = [], {}, {}

    for name, model in models.items():
        t0 = time.time()
        model.fit(X_train, y_train)
        proba = model.predict_proba(X_test)[:, 1]
        pred = (proba >= 0.5).astype(int)
        fpr, tpr, _ = roc_curve(y_test, proba)
        idx = np.linspace(0, len(fpr) - 1, min(60, len(fpr))).astype(int)
        rocs[name] = (fpr, tpr)
        results.append({
            "name": name,
            "accuracy": round(accuracy_score(y_test, pred), 4),
            "precision": round(precision_score(y_test, pred, zero_division=0), 4),
            "recall": round(recall_score(y_test, pred), 4),
            "f1": round(f1_score(y_test, pred), 4),
            "roc_auc": round(roc_auc_score(y_test, proba), 4),
            "train_seconds": round(time.time() - t0, 1),
            "roc": {"fpr": [round(float(v), 4) for v in fpr[idx]], "tpr": [round(float(v), 4) for v in tpr[idx]]},
            "confusion": confusion_matrix(y_test, pred).tolist(),
        })
        fitted[name] = model
        print(f"  {name:<22} AUC={results[-1]['roc_auc']:.3f}  F1={results[-1]['f1']:.3f}  ({results[-1]['train_seconds']} s)")

    best = max(results, key=lambda r: r["roc_auc"])["name"]
    joblib.dump(fitted[best], ARTIFACTS / "session_purchase.joblib")

    # référence naïve : prédire le taux moyen d'achat pour toutes les sessions
    dummy = DummyClassifier(strategy="prior").fit(X_train, y_train)
    baseline = {"name": "Référence : taux moyen", "roc_auc": round(roc_auc_score(y_test, dummy.predict_proba(X_test)[:, 1]), 4),
                "f1": 0.0, "recall": 0.0}
    print(f"  {baseline['name']:<22} AUC={baseline['roc_auc']:.3f}")

    # --- figures
    fig, ax = plt.subplots(figsize=(9, 3.8))
    metrics = ["roc_auc", "f1", "precision", "recall"]
    labels = ["AUC ROC", "F1", "Précision", "Rappel"]
    width = 0.2
    for i, r in enumerate(results):
        ax.bar(np.arange(4) + i * width, [r[m] for m in metrics], width, label=r["name"], color=COLORS[i])
    ax.set_xticks(np.arange(4) + 1.5 * width, labels)
    ax.set_ylim(0, 1)
    ax.legend(ncol=2, fontsize=8)
    ax.set_title("Achat en session : comparaison des 4 modèles de classification")
    save(fig, "ml_classification_comparaison.png")

    fig, ax = plt.subplots(figsize=(5.2, 4.6))
    for i, r in enumerate(results):
        fpr, tpr = rocs[r["name"]]
        ax.plot(fpr, tpr, color=COLORS[i], lw=2, label=f"{r['name']} (AUC {r['roc_auc']:.3f})")
    ax.plot([0, 1], [0, 1], "--", color="#999999", lw=1)
    ax.set_xlabel("Taux de faux positifs"); ax.set_ylabel("Taux de vrais positifs")
    ax.set_title("Courbes ROC")
    ax.legend(fontsize=8, loc="lower right")
    save(fig, "ml_roc.png")

    cm = np.array(next(r for r in results if r["name"] == best)["confusion"])
    fig, ax = plt.subplots(figsize=(4.4, 3.8))
    ax.imshow(cm, cmap="Greens")
    for (i, j), v in np.ndenumerate(cm):
        ax.text(j, i, f"{v:,}".replace(",", " "), ha="center", va="center", color="white" if v > cm.max() / 2 else "black")
    ax.set_xticks([0, 1], ["Pas d'achat", "Achat"]); ax.set_yticks([0, 1], ["Pas d'achat", "Achat"])
    ax.set_xlabel("Prédit"); ax.set_ylabel("Réel")
    ax.set_title(f"Matrice de confusion — {best}")
    save(fig, "ml_confusion.png")

    return {
        "task": "classification",
        "title": "Probabilité d'achat pendant une session",
        "target": "has_purchase",
        "features": SESSION_FEATURES,
        "n_sessions": int(len(df)),
        "n_train": int(len(X_train)),
        "n_test": int(len(X_test)),
        "positive_rate": round(float(y.mean()), 4),
        # les modèles sont entraînés avec des poids équilibrés : leurs probabilités
        # sont recalibrées sur le vrai taux d'achat au moment de la prédiction
        "class_weight": "balanced",
        "empirical_rates": empirical,
        "selection_metric": "roc_auc",
        "best": best,
        "models": results,
        "baseline": baseline,
    }


# ======================================================================
# 2. REGRESSION : CHIFFRE D'AFFAIRES JOURNALIER
# ======================================================================

def train_regression(conn):
    print("Régression : chargement des ventes journalières…")
    raw = query(conn, """
        SELECT d.sale_date, COALESCE(c.level1, 'autres') AS family, SUM(d.revenue)::float AS revenue
        FROM daily_sales d LEFT JOIN categories c ON c.category_id = d.category_id
        GROUP BY 1, 2""")
    top = raw.groupby("family")["revenue"].sum().sort_values(ascending=False).head(TOP_FAMILIES).index.tolist()
    raw["family"] = raw["family"].where(raw["family"].isin(top), "autres")
    history = raw.groupby(["sale_date", "family"], as_index=False)["revenue"].sum()

    # chaque famille doit avoir tous les jours (0 si aucune vente)
    days = pd.date_range(history["sale_date"].min(), history["sale_date"].max()).date
    families = sorted(history["family"].unique())
    full = pd.MultiIndex.from_product([days, families], names=["sale_date", "family"])
    history = history.set_index(["sale_date", "family"]).reindex(full, fill_value=0.0).reset_index()
    history.to_csv(ARTIFACTS / "sales_history.csv", index=False)

    data = forecast_rows(history, families)
    cols = forecast_feature_columns(families)
    cutoff = sorted(data["sale_date"].unique())[-TEST_DAYS]
    train, test = data[data["sale_date"] < cutoff], data[data["sale_date"] >= cutoff]
    print(f"  {len(families)} familles, {len(train)} lignes d'entraînement, {len(test)} lignes de test")

    models = {
        "Régression Ridge": make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
        "Arbre de décision": DecisionTreeRegressor(max_depth=6, min_samples_leaf=5, random_state=42),
        "Forêt aléatoire": RandomForestRegressor(n_estimators=300, min_samples_leaf=3, n_jobs=-1, random_state=42),
        "Gradient boosting": HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, random_state=42),
    }

    results, fitted, preds = [], {}, {}

    for name, model in models.items():
        model.fit(train[cols], train["revenue"])
        p = np.clip(model.predict(test[cols]), 0, None)
        preds[name] = p
        y = test["revenue"].to_numpy()
        mask = y > 0
        results.append({
            "name": name,
            "mae": round(float(mean_absolute_error(y, p)), 2),
            "rmse": round(float(np.sqrt(mean_squared_error(y, p))), 2),
            "r2": round(float(r2_score(y, p)), 4),
            "mape": round(float(np.mean(np.abs((y[mask] - p[mask]) / y[mask])) * 100), 2) if mask.any() else None,
        })
        fitted[name] = model
        print(f"  {name:<20} MAE={results[-1]['mae']:,.0f}  R²={results[-1]['r2']:.3f}".replace(",", " "))

    # références naïves : la veille, et le même jour de la semaine précédente
    baselines = []
    for name, column in [("Référence : valeur de la veille", "lag1"), ("Référence : même jour la semaine précédente", "lag7")]:
        y, p = test["revenue"].to_numpy(), test[column].to_numpy()
        baselines.append({"name": name, "mae": round(float(mean_absolute_error(y, p)), 2),
                          "rmse": round(float(np.sqrt(mean_squared_error(y, p))), 2), "r2": round(float(r2_score(y, p)), 4)})
        print(f"  {name:<44} MAE={baselines[-1]['mae']:,.0f}  R²={baselines[-1]['r2']:.3f}".replace(",", " "))

    best = min(results, key=lambda r: r["mae"])["name"]
    # le meilleur modèle est réentraîné sur toutes les données pour les prévisions
    final = fitted[best]
    final.fit(data[cols], data["revenue"])
    joblib.dump({"model": final, "families": families}, ARTIFACTS / "sales_forecast.joblib")

    test = test.assign(pred=preds[best])
    totals = test.groupby("sale_date")[["revenue", "pred"]].sum().reset_index()

    # --- figures
    fig, ax = plt.subplots(figsize=(8, 3.6))
    x = np.arange(len(results))
    ax.bar(x - 0.2, [r["mae"] for r in results], 0.4, label="MAE", color=GREEN)
    ax.bar(x + 0.2, [r["rmse"] for r in results], 0.4, label="RMSE", color=LIGHT)
    ax.set_xticks(x, [r["name"] for r in results])
    ax.set_ylabel("Erreur ($ par famille et par jour)")
    ax.legend()
    ax.set_title("Prévision des ventes : comparaison des 4 modèles de régression")
    save(fig, "ml_regression_comparaison.png")

    all_days = history.groupby("sale_date")["revenue"].sum().reset_index()
    fig, ax = plt.subplots(figsize=(10, 3.8))
    ax.plot(all_days["sale_date"], all_days["revenue"] / 1e6, color=GREY, lw=1.5, label="Réel")
    ax.plot(totals["sale_date"], totals["pred"] / 1e6, color=GREEN, lw=2, marker="o", ms=3, label=f"Prévu ({best})")
    ax.axvline(cutoff, color="#999999", ls="--", lw=1)
    ax.text(cutoff, ax.get_ylim()[1] * 0.95, "  période de test", color="#666666")
    ax.set_ylabel("Chiffre d'affaires (M$)")
    ax.set_title("Chiffre d'affaires journalier total : réel et prévu sur la période de test")
    ax.legend()
    save(fig, "ml_prevision.png")

    return {
        "task": "regression",
        "title": "Prévision du chiffre d'affaires journalier",
        "target": "revenue",
        "families": families,
        "n_train": int(len(train)),
        "n_test": int(len(test)),
        "test_days": TEST_DAYS,
        "selection_metric": "mae",
        "best": best,
        "models": results,
        "baselines": baselines,
        "test_totals": [{"date": str(d), "actual": round(float(a), 2), "predicted": round(float(p), 2)}
                        for d, a, p in totals[["sale_date", "revenue", "pred"]].itertuples(index=False)],
    }


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    FIGURES.mkdir(parents=True, exist_ok=True)
    conn = connect()
    metrics = {"session_purchase": train_classification(conn), "sales_forecast": train_regression(conn)}
    (ARTIFACTS / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Terminé :", ARTIFACTS / "metrics.json")


if __name__ == "__main__":
    main()
