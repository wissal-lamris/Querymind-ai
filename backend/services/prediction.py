"""Modules B et C : prédictions et routage des questions prédictives."""

import json
import re
import unicodedata
from datetime import date
from pathlib import Path

import joblib
import pandas as pd

from ml.features import recursive_forecast, session_frame

ARTIFACTS = Path(__file__).resolve().parents[2] / "ml" / "artifacts"

WEEKDAYS = {"lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4, "samedi": 5, "dimanche": 6}

# noms de familles en français -> nom dans la base (categories.level1)
FAMILY_WORDS = {
    "electronique": "electronics", "electronics": "electronics", "smartphone": "electronics", "telephone": "electronics",
    "electromenager": "appliances", "appliances": "appliances",
    "informatique": "computers", "ordinateur": "computers", "computers": "computers",
    "vetement": "apparel", "habillement": "apparel", "apparel": "apparel",
    "meuble": "furniture", "mobilier": "furniture", "furniture": "furniture",
    "construction": "construction", "bricolage": "construction",
    "enfant": "kids", "kids": "kids", "jouet": "kids",
    "auto": "auto", "voiture": "auto",
    "sport": "sport", "accessoire": "accessories", "accessories": "accessories",
}

CLASSIF_WORDS = ("probabilit", "chance", "risque", "va acheter", "vont acheter", "finir par un achat",
                 "se terminer par un achat", "se termine par un achat", "convertir")
FORECAST_WORDS = ("prevoi", "prevision", "predi", "predire", "forecast", "anticip", "estime")
FUTURE_WORDS = ("prochain", "demain", "a venir", "futur", "suivant")
SALES_WORDS = ("vente", "chiffre d'affaires", "chiffre d affaires", "revenu", "achats", "ca ")


class PredictionUnavailable(Exception):
    """Les modèles n'ont pas encore été entraînés."""


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c)).replace("’", "'")


class PredictionService:

    def __init__(self, artifacts: Path = ARTIFACTS):
        self.artifacts = artifacts
        self._metrics = None
        self._classifier = None
        self._forecaster = None
        self._history = None

    # ------------------------------------------------------------------
    # chargement paresseux
    # ------------------------------------------------------------------

    def metrics(self) -> dict:
        if self._metrics is None:
            path = self.artifacts / "metrics.json"
            if not path.exists():
                raise PredictionUnavailable(
                    "Les modèles ne sont pas encore entraînés : lancez « python ml/train.py »."
                )
            self._metrics = json.loads(path.read_text(encoding="utf-8"))
        return self._metrics

    def _load(self):
        self.metrics()
        if self._classifier is None:
            self._classifier = joblib.load(self.artifacts / "session_purchase.joblib")
            bundle = joblib.load(self.artifacts / "sales_forecast.joblib")
            self._forecaster, self._families = bundle["model"], bundle["families"]
            self._history = pd.read_csv(self.artifacts / "sales_history.csv", parse_dates=["sale_date"])

    # ------------------------------------------------------------------
    # module C : prédictions e-commerce
    # ------------------------------------------------------------------

    def session_probability(self, n_views, n_carts, start_hour, start_dow) -> dict:
        self._load()
        x = session_frame(n_views, n_carts, start_hour, start_dow)
        info = self.metrics()["session_purchase"]
        proba = self.calibrate(float(self._classifier.predict_proba(x)[0, 1]), info)
        return {
            "task": "classification",
            "title": info["title"],
            "inputs": {"n_views": n_views, "n_carts": n_carts,
                       "start_hour": start_hour, "start_dow": start_dow},
            "probability": round(proba, 4),
            "model": info["best"],
            "models": [{k: v for k, v in m.items() if k not in ("roc", "confusion")} for m in info["models"]],
            "base_rate": info["positive_rate"],
        }

    @staticmethod
    def calibrate(p: float, info: dict) -> float:
        """Ramène une probabilité « poids équilibrés » au vrai taux d'achat.

        Avec class_weight="balanced", le modèle se comporte comme si 50 % des
        sessions achetaient. Correction de l'a priori (taux réel pi) :
        p' = p·pi / (p·pi + (1 - p)·(1 - pi)).
        """

        if info.get("class_weight") != "balanced":
            return p
        pi = info["positive_rate"]
        return p * pi / (p * pi + (1 - p) * (1 - pi))

    def forecast(self, family: str | None, days: int) -> dict:
        self._load()
        days = max(1, min(int(days), 30))
        families = self._families
        targets = [family] if family in families else families
        series = None

        for fam in targets:
            values = pd.DataFrame(recursive_forecast(self._forecaster, self._history, families, fam, days))
            series = values if series is None else series.assign(value=series["value"] + values["value"])

        hist = self._history if family not in families else self._history[self._history["family"] == family]
        hist = hist.groupby("sale_date")["revenue"].sum().tail(30)
        info = self.metrics()["sales_forecast"]
        return {
            "task": "regression",
            "title": info["title"],
            "family": family if family in families else None,
            "families": families,
            "days": days,
            "model": info["best"],
            "models": info["models"],
            "history": [{"date": str(d.date()), "value": round(float(v), 2)} for d, v in hist.items()],
            "forecast": series.to_dict("records"),
            "total": round(float(series["value"].sum()), 2),
        }

    # ------------------------------------------------------------------
    # module B : routage d'une question vers une prédiction
    # ------------------------------------------------------------------

    @staticmethod
    def detect(question: str) -> str | None:
        """Renvoie 'classification', 'regression' ou None (question descriptive)."""

        q = normalize(question)
        if any(w in q for w in CLASSIF_WORDS) and any(w in q for w in ("session", "visite", "visiteur", "client", "achat", "acheter")):
            return "classification"
        if any(w in q for w in FORECAST_WORDS) or (any(w in q for w in FUTURE_WORDS) and any(w in q for w in SALES_WORDS)):
            return "regression"
        return None

    @staticmethod
    def parse_session(question: str) -> dict:
        q = normalize(question)

        def number(pattern, default):
            m = re.search(pattern, q)
            return float(m.group(1)) if m else default

        dow = next((d for name, d in WEEKDAYS.items() if name in q), date.today().weekday())
        if "week-end" in q or "weekend" in q:
            dow = 5
        return {
            "n_views": number(r"(\d+)\s*(?:vues?|consultations?|produits? vus?|pages?)", 3),
            "n_carts": number(r"(\d+)\s*(?:ajouts?|articles?|produits?)?\s*(?:au|dans le|en)?\s*panier", 0),
            "start_hour": min(number(r"(\d{1,2})\s*h(?:eures?)?\b", 12), 23),
            "start_dow": dow,
        }

    @staticmethod
    def parse_forecast(question: str) -> dict:
        q = normalize(question)
        family = next((fam for word, fam in FAMILY_WORDS.items() if word in q), None)
        m = re.search(r"(\d+)\s*(?:prochains?\s*)?jours?", q)
        if m:
            days = int(m.group(1))
        elif "mois" in q:
            days = 30
        elif "demain" in q:
            days = 1
        else:
            days = 7
        return {"family": family, "days": days}

    def answer(self, question: str) -> dict | None:
        """Réponse prédictive à une question, ou None si elle n'est pas prédictive."""

        task = self.detect(question)
        if task is None:
            return None
        if task == "classification":
            params = self.parse_session(question)
            result = self.session_probability(**params)
            result["explanation"] = (
                "Question prédictive détectée : classification (achat ou non). "
                f"Les 4 modèles ont été comparés ; le meilleur selon l'AUC ROC est « {result['model']} »."
            )
        else:
            params = self.parse_forecast(question)
            result = self.forecast(**params)
            result["explanation"] = (
                "Question prédictive détectée : régression (montant futur). "
                f"Les 4 modèles ont été comparés ; le meilleur selon la MAE est « {result['model']} »."
            )
        return result
