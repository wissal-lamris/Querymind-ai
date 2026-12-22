"""Évaluation des modules B et C sur les modèles réellement entraînés.

À lancer après « python ml/train.py ». Comme pour le choix du LLM, on vérifie
que les modèles font mieux qu'une règle simple et qu'ils ont un comportement
cohérent, et que le routeur envoie chaque question au bon module.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app, authenticated_user, get_assistant
from backend.services.prediction import PredictionService


TRAINED = (Path(__file__).resolve().parents[1] / "ml" / "artifacts" / "metrics.json").exists()
needs_models = pytest.mark.skipif(not TRAINED, reason="Lancez d'abord python ml/train.py")


@pytest.fixture(scope="module")
def service():
    return PredictionService()


# ==========================================
# 1. BANC D'ESSAI DU ROUTEUR (MODULE B)
# ==========================================

ROUTER_BENCHMARK = [
    # questions descriptives -> Text-to-SQL
    ("Quel est le chiffre d'affaires total ?", None),
    ("Combien de marques y a-t-il ?", None),
    ("Quel jour a eu le plus d'achats ?", None),
    ("Quelles sont les 10 marques qui vendent le plus ?", None),
    ("Combien de clients ont fait au moins un achat ?", None),
    ("Quel est le panier moyen ?", None),
    ("Combien de sessions se terminent par un achat ?", None),
    ("Quel est le chiffre d'affaires de l'électronique en novembre ?", None),
    ("Quelle catégorie a le plus de produits ?", None),
    ("Quel est le taux de conversion par jour ?", None),
    # classification -> probabilité d'achat
    ("Quelle est la probabilité qu'une session avec 8 vues se termine par un achat ?", "classification"),
    ("Quelles sont les chances qu'un visiteur avec 2 ajouts au panier va acheter ?", "classification"),
    ("Probabilité d'achat d'une visite de 15 minutes le samedi à 21h ?", "classification"),
    ("Quel est le risque qu'un client ne finisse pas par un achat ?", "classification"),
    ("Est-ce que cette session va se terminer par un achat avec 3 produits au panier ? Donne la probabilité", "classification"),
    # régression -> prévision des ventes
    ("Prévois le chiffre d'affaires des 7 prochains jours", "regression"),
    ("Quelles seront les ventes de la semaine prochaine ?", "regression"),
    ("Prédis les ventes de l'électronique pour les 10 prochains jours", "regression"),
    ("Prévision du chiffre d'affaires de l'électroménager demain", "regression"),
    ("Estime les ventes du mois prochain", "regression"),
    ("Anticipe le chiffre d'affaires des vêtements sur 14 jours", "regression"),
    ("Quel chiffre d'affaires pour les 3 prochains jours ?", "regression"),
]


@pytest.mark.parametrize("question, expected", ROUTER_BENCHMARK)
def test_router_benchmark(question, expected):
    assert PredictionService.detect(question) == expected


def test_router_accuracy():
    correct = sum(PredictionService.detect(q) == e for q, e in ROUTER_BENCHMARK)
    print(f"\nRouteur : {correct}/{len(ROUTER_BENCHMARK)} questions bien routées")
    assert correct == len(ROUTER_BENCHMARK)


# ==========================================
# 2. CLASSIFICATION : ACHAT EN SESSION (MODULE C)
# ==========================================

@needs_models
def test_classification_beats_baseline(service):
    info = service.metrics()["session_purchase"]
    baseline = info["baseline"]["roc_auc"]

    for model in info["models"]:
        assert model["roc_auc"] > baseline + 0.1, model["name"]


@needs_models
def test_classification_quality(service):
    info = service.metrics()["session_purchase"]
    best = next(m for m in info["models"] if m["name"] == info["best"])

    assert best["roc_auc"] >= 0.85
    # le meilleur modèle retrouve au moins la moitié des sessions avec achat
    assert best["recall"] >= 0.5


@needs_models
@pytest.mark.parametrize("more, less", [
    ({"n_carts": 2}, {"n_carts": 0}),
    ({"n_views": 15, "n_carts": 2}, {"n_views": 1, "n_carts": 0}),
])
def test_probability_is_coherent(service, more, less):
    base = {"n_views": 5, "n_carts": 0, "start_hour": 20, "start_dow": 2}

    high = service.session_probability(**(base | more))["probability"]
    low = service.session_probability(**(base | less))["probability"]

    assert high > low


def test_calibration_formula():
    info = {"class_weight": "balanced", "positive_rate": 0.06}

    # 50 % « équilibré » = le taux moyen réel
    assert PredictionService.calibrate(0.5, info) == pytest.approx(0.06)
    # la correction garde l'ordre des sessions
    assert PredictionService.calibrate(0.9, info) > PredictionService.calibrate(0.6, info)
    assert PredictionService.calibrate(0.953, info) < 0.7


@needs_models
def test_probabilities_match_reality(service):
    """La probabilité prédite reste proche du taux d'achat réellement observé."""

    rates = service.metrics()["session_purchase"]["empirical_rates"]
    if rates["with_cart"] is None or rates["without_cart"] is None:
        pytest.skip("Pas assez de sessions avec et sans panier dans l'échantillon.")

    with_cart = service.session_probability(n_views=5, n_carts=1, start_hour=14, start_dow=2)["probability"]
    without_cart = service.session_probability(n_views=5, n_carts=0, start_hour=14, start_dow=2)["probability"]

    print(f"\nAvec panier : prédit {with_cart:.1%}, réel {rates['with_cart']:.1%}")
    print(f"Sans panier : prédit {without_cart:.1%}, réel {rates['without_cart']:.1%}")

    assert abs(with_cart - rates["with_cart"]) < 0.25
    assert abs(without_cart - rates["without_cart"]) < 0.10


@needs_models
def test_no_target_leakage(service):
    """Une session très courte (1 vue, aucun panier) ne doit pas sembler presque sûre d'acheter.

    Ce test a révélé une fuite : la durée de la session incluait le temps des
    achats eux-mêmes. Elle a été retirée des variables.
    """

    p = service.session_probability(n_views=1, n_carts=0, start_hour=20, start_dow=2)["probability"]

    assert p < 0.5


@needs_models
@pytest.mark.parametrize("n_views, n_carts, hour, dow", [
    (1, 0, 0, 0), (1, 0, 3, 6), (50, 10, 23, 5), (10000, 1000, 12, 1),
])
def test_probability_bounds(service, n_views, n_carts, hour, dow):
    p = service.session_probability(n_views, n_carts, hour, dow)["probability"]

    assert 0.0 <= p <= 1.0


# ==========================================
# 3. REGRESSION : PREVISION DES VENTES (MODULE C)
# ==========================================

@needs_models
def test_regression_beats_naive_baselines(service):
    info = service.metrics()["sales_forecast"]
    best = next(m for m in info["models"] if m["name"] == info["best"])

    for baseline in info["baselines"]:
        assert best["mae"] < baseline["mae"], (
            f"{best['name']} (MAE {best['mae']:.0f}) ne fait pas mieux que "
            f"« {baseline['name']} » (MAE {baseline['mae']:.0f})"
        )


@needs_models
@pytest.mark.parametrize("days", [1, 7, 30])
def test_forecast_shape(service, days):
    result = service.forecast(None, days)

    assert len(result["forecast"]) == days
    assert all(d["value"] >= 0 for d in result["forecast"])
    assert result["total"] == pytest.approx(sum(d["value"] for d in result["forecast"]), rel=1e-6)


@needs_models
def test_forecast_family_is_part_of_total(service):
    total = service.forecast(None, 7)["total"]
    families = service.metrics()["sales_forecast"]["families"]

    parts = sum(service.forecast(f, 7)["total"] for f in families)

    assert parts == pytest.approx(total, rel=1e-6)

    if len(families) > 1:
        assert service.forecast(families[0], 7)["total"] < total


@needs_models
def test_forecast_order_of_magnitude(service):
    """La prévision reste du même ordre de grandeur que l'historique récent."""

    result = service.forecast(None, 7)
    recent = sum(d["value"] for d in result["history"][-7:]) / 7
    predicted = result["total"] / 7

    assert 0.2 * recent <= predicted <= 5 * recent


# ==========================================
# 4. DE LA QUESTION A LA PREDICTION (API, vrais modèles)
# ==========================================

@pytest.fixture
def client():
    app.dependency_overrides[authenticated_user] = lambda: "test_user"
    app.dependency_overrides[get_assistant] = lambda: None
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


@needs_models
@pytest.mark.parametrize("question, task", [
    ("Quelle est la probabilité qu'une session avec 8 vues et 1 ajout au panier se termine par un achat ?", "classification"),
    ("Prévois le chiffre d'affaires de l'électronique pour les 7 prochains jours", "regression"),
])
def test_question_to_prediction(client, question, task):
    data = client.post("/api/queries/ask", json={"question": question}).json()

    assert data["status"] == "prediction"
    assert data["prediction"]["task"] == task
    assert len(data["prediction"]["models"]) == 4
