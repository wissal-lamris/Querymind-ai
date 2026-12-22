
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app, authenticated_user, get_assistant, get_predictor
from backend.services.prediction import PredictionService, PredictionUnavailable


ARTIFACTS = Path(__file__).resolve().parents[1] / "ml" / "artifacts"
TRAINED = (ARTIFACTS / "metrics.json").exists()


# ==========================================
# ROUTAGE DES QUESTIONS (MODULE B)
# ==========================================

@pytest.mark.parametrize("question, expected", [
    ("Quelle est la probabilité qu'une session avec 8 vues se termine par un achat ?", "classification"),
    ("Quelles sont les chances qu'un visiteur va acheter ?", "classification"),
    ("Prévois le chiffre d'affaires des 7 prochains jours", "regression"),
    ("Quelles seront les ventes de la semaine prochaine ?", "regression"),
    ("Prédis les ventes de l'électronique", "regression"),
    ("Quel est le chiffre d'affaires total ?", None),
    ("Combien de clients ont fait au moins un achat ?", None),
    ("Quel jour a eu le plus d'achats ?", None),
    ("Quelle marque a le plus de produits ?", None),
])
def test_detect(question, expected):
    assert PredictionService.detect(question) == expected


def test_parse_session():
    params = PredictionService.parse_session(
        "Probabilité d'achat pour une session de 12 minutes avec 8 vues et "
        "2 ajouts au panier, samedi à 20h ?"
    )

    assert params == {
        "n_views": 8.0,
        "n_carts": 2.0,
        "start_hour": 20.0,
        "start_dow": 5,
    }


@pytest.mark.parametrize("question, family, days", [
    ("Prévois les ventes de l'électronique pour les 10 prochains jours", "electronics", 10),
    ("Prévision du chiffre d'affaires de l'électroménager demain", "appliances", 1),
    ("Prévois les ventes du mois prochain", None, 30),
    ("Prévois les ventes", None, 7),
])
def test_parse_forecast(question, family, days):
    assert PredictionService.parse_forecast(question) == {"family": family, "days": days}


def test_missing_models(tmp_path):
    service = PredictionService(artifacts=tmp_path)

    with pytest.raises(PredictionUnavailable):
        service.metrics()

    # une question descriptive ne demande pas les modèles
    assert service.answer("Quel est le chiffre d'affaires total ?") is None


# ==========================================
# MODELES ENTRAINES (après python ml/train.py)
# ==========================================

@pytest.mark.skipif(not TRAINED, reason="Lancez d'abord python ml/train.py")
def test_trained_metrics():
    metrics = PredictionService().metrics()

    assert len(metrics["session_purchase"]["models"]) == 4
    assert len(metrics["sales_forecast"]["models"]) == 4


@pytest.mark.skipif(not TRAINED, reason="Lancez d'abord python ml/train.py")
def test_trained_session_probability():
    result = PredictionService().session_probability(8, 2, 20, 5)

    assert 0 <= result["probability"] <= 1


@pytest.mark.skipif(not TRAINED, reason="Lancez d'abord python ml/train.py")
def test_trained_forecast():
    result = PredictionService().forecast(None, 7)

    assert len(result["forecast"]) == 7
    assert all(day["value"] >= 0 for day in result["forecast"])


# ==========================================
# API (modèles simulés)
# ==========================================

class FakePredictor(PredictionService):

    def metrics(self):
        return {"session_purchase": {"best": "Forêt aléatoire"}, "sales_forecast": {"best": "Forêt aléatoire"}}

    def session_probability(self, **kwargs):
        return {"task": "classification", "probability": 0.42, "inputs": kwargs, "model": "Forêt aléatoire"}

    def forecast(self, family, days):
        return {"task": "regression", "family": family, "model": "Forêt aléatoire", "forecast": [{"date": "2019-12-01", "value": 1.0}] * days}


@pytest.fixture
def client():
    app.dependency_overrides[authenticated_user] = lambda: "test_user"
    app.dependency_overrides[get_predictor] = lambda: FakePredictor()
    app.dependency_overrides[get_assistant] = lambda: None

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def test_api_models(client):
    response = client.get("/api/predictions/models")

    assert response.status_code == 200
    assert response.json()["session_purchase"]["best"] == "Forêt aléatoire"


def test_api_session(client):
    response = client.post("/api/predictions/session", json={
        "n_views": 8, "n_carts": 2, "start_hour": 20, "start_dow": 5,
    })

    assert response.status_code == 200
    assert response.json()["probability"] == 0.42


def test_api_session_invalid(client):
    response = client.post("/api/predictions/session", json={
        "n_views": 0, "n_carts": 2, "start_hour": 30, "start_dow": 5,
    })

    assert response.status_code == 422


def test_api_forecast(client):
    response = client.get("/api/predictions/forecast?days=5&family=electronics")

    assert response.status_code == 200
    assert len(response.json()["forecast"]) == 5


def test_api_forecast_invalid_days(client):
    assert client.get("/api/predictions/forecast?days=90").status_code == 422


def test_ask_routes_to_prediction(client):
    response = client.post("/api/queries/ask", json={"question": "Prévois les ventes des 3 prochains jours"})

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "prediction"
    assert data["prediction"]["task"] == "regression"
    assert len(data["prediction"]["forecast"]) == 3


def test_predictions_require_authentication():
    with TestClient(app) as raw:
        assert raw.get("/api/predictions/models").status_code in (401, 403)
