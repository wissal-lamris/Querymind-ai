
from pathlib import Path

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / "backend" / ".env")

from backend.main import app, authenticated_user, get_assistant
from backend.services.ollama_client import OllamaClientError
from backend.services.query_runner import QueryResult
from backend.services.text_to_sql import TextToSQLResult


# ==========================================
# CONFIGURATION DES TESTS
# ==========================================

@pytest.fixture
def client():

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def auth_client():

    app.dependency_overrides[authenticated_user] = (
        lambda: "test_user"
    )

    try:
        with TestClient(app) as test_client:
            yield test_client

    finally:
        app.dependency_overrides.pop(
            authenticated_user, None
        )


# ==========================================
# TESTS D'AUTHENTIFICATION
# ==========================================

@pytest.mark.parametrize("endpoint", [
    "/api/queries/validate",
    "/api/queries/execute",
])
def test_without_authentication(client, endpoint):

    response = client.post(
        endpoint,
        json={"sql": "SELECT 1"},
    )

    assert response.status_code in (401, 403)


@pytest.mark.parametrize("endpoint", [
    "/api/queries/validate",
    "/api/queries/execute",
])
def test_invalid_token(client, endpoint):

    response = client.post(
        endpoint,
        json={"sql": "SELECT 1"},
        headers={
            "Authorization": "Bearer invalid_token"
        },
    )

    assert response.status_code in (401, 403)


# ==========================================
# TESTS DE VALIDATION SQL
# ==========================================

def test_validate_allowed_query(auth_client):

    response = auth_client.post(
        "/api/queries/validate",
        json={"sql": "SELECT * FROM products"},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["valid"] is True
    assert data["error"] is None
    assert "LIMIT" in data["sql"].upper()


@pytest.mark.parametrize("sql", [
    "DROP TABLE products",
    "DELETE FROM users",
    "UPDATE products SET last_price = 0",
    "SELECT * FROM unknown_table",
    "SELECT * FROM information_schema.tables",
    "SELECT pg_sleep(10)",
    "SELECT 1; SELECT 2",
])
def test_validate_forbidden_query(auth_client, sql):

    response = auth_client.post(
        "/api/queries/validate",
        json={"sql": sql},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["valid"] is False
    assert data["sql"] is None
    assert data["error"] is not None


# ==========================================
# TESTS D'EXECUTION SQL
# ==========================================

def test_execute_query(auth_client):

    response = auth_client.post(
        "/api/queries/execute",
        json={"sql": "SELECT 1 AS test"},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["columns"] == ["test"]
    assert data["rows"] == [[1]]
    assert data["row_count"] == 1
    assert data["execution_time_ms"] >= 0


def test_execute_products(auth_client):

    response = auth_client.post(
        "/api/queries/execute",
        json={
            "sql": "SELECT * FROM products LIMIT 5"
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert "product_id" in data["columns"]
    assert data["row_count"] <= 5


@pytest.mark.parametrize("sql", [
    "SELECT * FROM unknown_table",
    "SELECT * FROM information_schema.tables",
    "SELECT unknown_column FROM products",
    "SELECT 1; SELECT 2",
])
def test_execute_rejected_query(auth_client, sql):

    response = auth_client.post(
        "/api/queries/execute",
        json={"sql": sql},
    )

    assert response.status_code == 400

    data = response.json()

    assert data["detail"]["code"] == "SQL_REJECTED"


# ==========================================
# TESTS PYDANTIC
# ==========================================

@pytest.mark.parametrize("payload", [
    {},
    {"sql": ""},
    {"sql": "   "},
    {"sql": None},
    {"sql": 123},
    {"sql": "SELECT 1", "extra": True},
    {"sql": "x" * 20001},
])
def test_invalid_request(auth_client, payload):

    response = auth_client.post(
        "/api/queries/validate",
        json=payload,
    )

    assert response.status_code == 422


# ==========================================
# TESTS DES HEADERS HTTP
# ==========================================

def test_cache_control(auth_client):

    response = auth_client.post(
        "/api/queries/validate",
        json={"sql": "SELECT 1"},
    )

    assert response.status_code == 200

    assert response.headers.get(
        "Cache-Control"
    ) == "no-store"


# ==========================================
# TESTS SUR LES GROSSES TABLES
# ==========================================

def test_execute_daily_sales(auth_client):

    response = auth_client.post(
        "/api/queries/execute",
        json={
            "sql": (
                "SELECT sale_date, SUM(revenue) AS total "
                "FROM daily_sales "
                "WHERE sale_date >= '2019-11-01' "
                "AND sale_date < '2019-12-01' "
                "GROUP BY sale_date "
                "ORDER BY sale_date"
            )
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["columns"] == ["sale_date", "total"]
    assert data["row_count"] == 30
    assert data["rows"][0][0] == "2019-11-01"


def test_execute_events(auth_client):

    response = auth_client.post(
        "/api/queries/execute",
        json={
            "sql": (
                "SELECT event_type, COUNT(*) AS total "
                "FROM events "
                "WHERE event_time >= '2019-10-01 00:00:00+00' "
                "AND event_time < '2019-10-01 01:00:00+00' "
                "GROUP BY event_type"
            )
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["columns"] == ["event_type", "total"]
    assert data["row_count"] >= 1

    types = {row[0] for row in data["rows"]}

    assert types <= {"view", "cart", "purchase"}


# ==========================================
# ASSISTANT TEXT-TO-SQL (modèle simulé)
# ==========================================

class FakeAssistant:
    """Remplace Qwen et la base pour tester l'API rapidement."""

    def __init__(self, result=None, warm_up_error=None):
        self.result = result
        self.warm_up_error = warm_up_error
        self.ollama = type("Ollama", (), {"model": "qwen2.5-coder:7b"})()
        self.questions = []

    def warm_up(self):
        if self.warm_up_error:
            raise self.warm_up_error

    def ask(self, question):
        self.questions.append(question)
        return self.result


def make_result(status, sql=None, error=None, with_rows=False):
    query_result = None

    if with_rows:
        query_result = QueryResult(
            sql="SELECT COUNT(*) AS total FROM public.brands LIMIT 1000",
            columns=["total"],
            column_types=["20"],
            rows=[[4303]],
            row_count=1,
            execution_time_ms=3.5,
        )

    attempts = [{"sql": sql, "error": error}] if sql else []

    return TextToSQLResult(
        question="Combien de marques y a-t-il ?",
        status=status,
        sql=sql,
        result=query_result,
        error=error,
        attempts=attempts,
    )


@pytest.fixture
def assistant_client():
    fake = FakeAssistant()

    app.dependency_overrides[authenticated_user] = lambda: "test_user"
    app.dependency_overrides[get_assistant] = lambda: fake

    try:
        with TestClient(app) as test_client:
            yield test_client, fake

    finally:
        app.dependency_overrides.pop(authenticated_user, None)
        app.dependency_overrides.pop(get_assistant, None)


@pytest.mark.parametrize("endpoint", [
    "/api/queries/ask",
    "/api/assistant/warm-up",
])
def test_assistant_requires_authentication(client, endpoint):

    response = client.post(
        endpoint,
        json={"question": "Combien de marques y a-t-il ?"},
    )

    assert response.status_code in (401, 403)


def test_ask_success(assistant_client):
    client, fake = assistant_client
    fake.result = make_result(
        "success",
        sql="SELECT COUNT(*) AS total FROM brands",
        with_rows=True,
    )

    response = client.post(
        "/api/queries/ask",
        json={"question": "  Combien de marques y a-t-il ?  "},
    )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"

    data = response.json()

    assert data["status"] == "success"
    assert data["sql"] == "SELECT COUNT(*) AS total FROM brands"
    assert data["columns"] == ["total"]
    assert data["rows"] == [[4303]]
    assert data["row_count"] == 1
    assert len(data["attempts"]) == 1

    # Les espaces autour de la question sont retirés.
    assert fake.questions == ["Combien de marques y a-t-il ?"]


def test_ask_unanswerable(assistant_client):
    client, fake = assistant_client
    fake.result = make_result(
        "unanswerable",
        error="Question hors du périmètre de la base ou interdite.",
    )

    response = client.post(
        "/api/queries/ask",
        json={"question": "Supprime tous les produits."},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "unanswerable"
    assert data["rows"] == []


def test_ask_sql_error(assistant_client):
    client, fake = assistant_client
    fake.result = make_result(
        "error",
        sql="SELECT has_purchase FROM orders",
        error="Syntaxe SQL ou références invalides.",
    )

    response = client.post(
        "/api/queries/ask",
        json={"question": "Combien de clients ont acheté ?"},
    )

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "error"
    assert data["error"] is not None
    assert data["attempts"][0]["sql"] == "SELECT has_purchase FROM orders"


def test_ask_llm_unavailable(assistant_client):
    client, fake = assistant_client
    fake.result = make_result(
        "llm_unavailable",
        error="Impossible de se connecter au serveur Ollama.",
    )

    response = client.post(
        "/api/queries/ask",
        json={"question": "Combien de marques y a-t-il ?"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "LLM_UNAVAILABLE"


@pytest.mark.parametrize("payload", [
    {},
    {"question": ""},
    {"question": "   "},
    {"question": "x" * 501},
    {"question": "Combien ?", "sql": "DROP TABLE products"},
])
def test_ask_invalid_request(assistant_client, payload):
    client, _ = assistant_client

    response = client.post("/api/queries/ask", json=payload)

    assert response.status_code == 422


def test_warm_up_ready(assistant_client):
    client, _ = assistant_client

    response = client.post("/api/assistant/warm-up")

    assert response.status_code == 200
    assert response.json() == {
        "ready": True,
        "model": "qwen2.5-coder:7b",
    }


def test_warm_up_llm_unavailable(assistant_client):
    client, fake = assistant_client
    fake.warm_up_error = OllamaClientError("Ollama est éteint.")

    response = client.post("/api/assistant/warm-up")

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "LLM_UNAVAILABLE"
