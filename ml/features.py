"""Variables utilisées par les modèles (partagées entre l'entraînement et l'API)."""

import numpy as np
import pandas as pd

# La durée de la session n'est PAS utilisée : elle inclut le temps des achats
# eux-mêmes (fuite de la cible). Voir l'évaluation dans tests/test_prediction_eval.py.
SESSION_FEATURES = ["n_views", "n_carts", "start_hour", "start_dow", "is_weekend"]


def session_frame(n_views, n_carts, start_hour, start_dow):
    """Une ligne de variables pour une session décrite par l'utilisateur."""

    return pd.DataFrame([{
        "n_views": float(n_views),
        "n_carts": float(n_carts),
        "start_hour": float(start_hour),
        "start_dow": float(start_dow),
        "is_weekend": float(start_dow >= 5),
    }])[SESSION_FEATURES]


def forecast_rows(history, families):
    """Variables de prévision pour chaque (famille, jour) à partir de l'historique.

    history : DataFrame (sale_date, family, revenue) trié par date.
    """

    rows = []

    for family, grp in history.groupby("family"):
        grp = grp.sort_values("sale_date").reset_index(drop=True)
        revenue = grp["revenue"].to_numpy()

        for i in range(7, len(grp)):
            rows.append(_row(family, grp["sale_date"].iloc[i], revenue[:i], families, i) | {"revenue": revenue[i]})

    return pd.DataFrame(rows)


def _row(family, day, past, families, day_index):
    day = pd.Timestamp(day)
    row = {
        "day_index": float(day_index),
        "dow": float(day.day_of_week),
        "is_weekend": float(day.day_of_week >= 5),
        "lag1": float(past[-1]),
        "lag7": float(past[-7]),
        "roll7": float(np.mean(past[-7:])),
        "sale_date": day.date(),
        "family": family,
    }

    for f in families:
        row[f"fam_{f}"] = float(family == f)

    return row


def forecast_feature_columns(families):
    return ["day_index", "dow", "is_weekend", "lag1", "lag7", "roll7"] + [f"fam_{f}" for f in families]


def recursive_forecast(model, history, families, family, days):
    """Prévision jour par jour : chaque prévision sert de passé pour la suivante."""

    grp = history[history["family"] == family].sort_values("sale_date")
    past = list(grp["revenue"].astype(float))
    last_day = pd.Timestamp(grp["sale_date"].iloc[-1])
    start_index = len(past)
    out = []

    for k in range(1, days + 1):
        day = last_day + pd.Timedelta(days=k)
        row = _row(family, day, np.array(past), families, start_index + k - 1)
        x = pd.DataFrame([row])[forecast_feature_columns(families)]
        value = max(float(model.predict(x)[0]), 0.0)
        past.append(value)
        out.append({"date": str(day.date()), "value": round(value, 2)})

    return out
