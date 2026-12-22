"""Profils Administrateur, Analyste et Utilisateur métier : chacun n'a accès qu'à ses droits."""

import pytest
from fastapi.testclient import TestClient

import backend.services.access as access
from backend.main import app, get_assistant, get_predictor
from backend.services.prediction import PredictionService
from backend.services.query_runner import QueryResult
from backend.services.text_to_sql import TextToSQLResult


ACCOUNTS = {
    "admin": ("admin", "admin-mot-de-passe-1"),
    "analyst": ("analyste", "analyste-mot-de-passe"),
    "business": ("metier", "metier-mot-de-passe-1"),
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("QM_ADMIN_USER", "admin")
    monkeypatch.setenv("QM_ADMIN_PASSWORD", ACCOUNTS["admin"][1])
    monkeypatch.setenv("QM_APP_USER", "analyste")
    monkeypatch.setenv("QM_APP_PASSWORD", ACCOUNTS["analyst"][1])
    monkeypatch.setenv("QM_BUSINESS_USER", "metier")
    monkeypatch.setenv("QM_BUSINESS_PASSWORD", ACCOUNTS["business"][1])
    monkeypatch.setenv("QM_JWT_SECRET", "s" * 40)
    monkeypatch.setattr(access, "POLICY_FILE", tmp_path / "policy.json")
    monkeypatch.setattr(access, "VALIDATION_FILE", tmp_path / "validation.json")
    metrics = tmp_path / "metrics.json"
    metrics.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(access, "METRICS_FILE", metrics)
    yield
    app.dependency_overrides.clear()


class FakePredictor(PredictionService):
    def metrics(self):
        return {"session_purchase": {"best": "Gradient boosting", "models": []},
                "sales_forecast": {"best": "Arbre de décision", "models": []}}

    def session_probability(self, **kwargs):
        return {"task": "classification", "probability": 0.25, "model": "Gradient boosting", "inputs": kwargs, "models": []}

    def forecast(self, family, days):
        return {"task": "regression", "model": "Arbre de décision", "forecast": [], "models": [], "total": 0}


class FakeAssistant:
    def __init__(self, sql):
        self.sql = sql

    def ask(self, question):
        result = QueryResult(sql=self.sql, columns=["n"], column_types=["20"], rows=[[1]], row_count=1, execution_time_ms=1.0)
        return TextToSQLResult(question=question, status="success", sql=self.sql, result=result,
                               attempts=[{"sql": self.sql, "error": None}])


@pytest.fixture
def client():
    app.dependency_overrides[get_predictor] = lambda: FakePredictor()
    with TestClient(app) as c:
        yield c


def login(client, role):
    username, password = ACCOUNTS[role]
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    assert response.json()["role"] == role
    return {"Authorization": "Bearer " + response.json()["access_token"]}


# ==========================================
# CONNEXION ET PROFIL
# ==========================================

@pytest.mark.parametrize("role, label", [
    ("admin", "Administrateur"), ("analyst", "Analyste"), ("business", "Utilisateur métier"),
])
def test_each_profile_logs_in(client, role, label):
    me = client.get("/api/me", headers=login(client, role)).json()

    assert me["role"] == role
    assert me["role_label"] == label


def test_wrong_password(client):
    response = client.post("/api/auth/login", json={"username": "metier", "password": "mauvais-mot-de-passe"})

    assert response.status_code == 401


@pytest.mark.parametrize("role, can_sql, can_train, can_admin", [
    ("admin", True, True, True),
    ("analyst", True, True, False),
    ("business", False, False, False),
])
def test_permissions_by_role(client, role, can_sql, can_train, can_admin):
    me = client.get("/api/me", headers=login(client, role)).json()

    assert me["can_write_sql"] is can_sql
    assert me["can_train"] is can_train
    assert me["can_validate"] is can_train
    assert me["can_admin"] is can_admin


def test_business_sees_only_aggregated_tables(client):
    me = client.get("/api/me", headers=login(client, "business")).json()

    assert "daily_sales" in me["tables"]
    for private in ("events", "users", "sessions", "user_features"):
        assert private not in me["tables"]


def test_token_role_cannot_be_forged(client):
    import jwt
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    forged = jwt.encode({"sub": "metier", "role": "admin", "iss": "querymind", "iat": now,
                         "exp": now + timedelta(minutes=5)}, "s" * 40, algorithm="HS256")

    assert client.get("/api/me", headers={"Authorization": "Bearer " + forged}).status_code == 401


# ==========================================
# SQL ET TABLES AUTORISEES
# ==========================================

def test_business_cannot_write_sql(client):
    response = client.post("/api/queries/execute", json={"sql": "SELECT 1"}, headers=login(client, "business"))

    assert response.status_code == 403


def test_analyst_blocked_on_removed_table(client):
    admin = login(client, "admin")
    policy = client.get("/api/admin/overview", headers=admin).json()["policy"]
    policy["tables"]["analyst"] = [t for t in policy["tables"]["analyst"] if t != "users"]
    client.put("/api/admin/policy", json=policy, headers=admin)

    response = client.post("/api/queries/validate", json={"sql": "SELECT * FROM users"}, headers=login(client, "analyst"))

    assert response.status_code == 403
    assert "users" in response.json()["detail"]


@pytest.mark.parametrize("sql, status", [
    ("SELECT SUM(revenue) FROM daily_sales", "success"),
    ("SELECT COUNT(*) FROM events", "forbidden"),
    ("SELECT u.user_id FROM users u JOIN orders o ON o.user_id = u.user_id", "forbidden"),
])
def test_business_question_respects_tables(client, sql, status):
    app.dependency_overrides[get_assistant] = lambda: FakeAssistant(sql)

    data = client.post("/api/queries/ask", json={"question": "Combien ?"}, headers=login(client, "business")).json()

    assert data["status"] == status


def test_schema_is_filtered_by_role():
    from backend.services.access import allowed_tables

    assert len(allowed_tables("admin")) == 9
    assert "events" not in allowed_tables("business")


# ==========================================
# PREDICTIONS : ENTRAINEMENT, VALIDATION, ACCES
# ==========================================

def test_business_needs_validated_model(client):
    business = login(client, "business")
    question = {"question": "Prévois le chiffre d'affaires des 7 prochains jours"}

    before = client.post("/api/queries/ask", json=question, headers=business).json()
    assert before["status"] == "forbidden"
    assert client.get("/api/predictions/forecast", headers=business).status_code == 403

    validated = client.post("/api/predictions/validate", json={"task": "sales_forecast"}, headers=login(client, "analyst"))
    assert validated.status_code == 200
    assert validated.json()["validated_by"] == "analyste"

    after = client.post("/api/queries/ask", json=question, headers=business).json()
    assert after["status"] == "prediction"


def test_business_cannot_validate_or_train(client):
    business = login(client, "business")

    assert client.post("/api/predictions/validate", json={"task": "sales_forecast"}, headers=business).status_code == 403
    assert client.post("/api/predictions/train", headers=business).status_code == 403


def test_retraining_cancels_validation(client):
    client.post("/api/predictions/validate", json={"task": "session_purchase"}, headers=login(client, "analyst"))
    assert "session_purchase" in access.validations()

    access.METRICS_FILE.write_text('{"nouveau": true}', encoding="utf-8")
    import os
    os.utime(access.METRICS_FILE, ns=(1, 1))

    assert "session_purchase" not in access.validations()


def test_admin_can_disable_business_predictions(client):
    client.post("/api/predictions/validate", json={"task": "session_purchase"}, headers=login(client, "analyst"))
    admin = login(client, "admin")
    policy = client.get("/api/admin/overview", headers=admin).json()["policy"]
    policy["modules"]["business_predictions"] = False
    client.put("/api/admin/policy", json=policy, headers=admin)

    me = client.get("/api/me", headers=login(client, "business")).json()

    assert me["predictions"]["session_purchase"] is False


# ==========================================
# ADMINISTRATION
# ==========================================

@pytest.mark.parametrize("role, expected", [("admin", 200), ("analyst", 403), ("business", 403)])
def test_admin_area(client, role, expected):
    assert client.get("/api/admin/overview", headers=login(client, role)).status_code == expected


def test_admin_overview_content(client):
    data = client.get("/api/admin/overview", headers=login(client, "admin")).json()

    assert {u["role"] for u in data["users"]} == {"admin", "analyst", "business"}
    assert len(data["tables"]) == 9
    assert "connection" in data


def test_policy_ignores_unknown_tables(client):
    admin = login(client, "admin")
    saved = client.put("/api/admin/policy", headers=admin, json={
        "tables": {"analyst": ["orders", "pg_user"], "business": ["daily_sales"]},
        "modules": {"ecommerce_predictions": True, "business_predictions": True},
    }).json()

    assert saved["tables"]["analyst"] == ["orders"]
