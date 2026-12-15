
import os
from pathlib import Path

import httpx
import pytest
from dotenv import load_dotenv

from backend.services.ollama_client import (
    OllamaClient,
    OllamaClientError,
)


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / "backend" / ".env")

EXPECTED_MODEL = "qwen2.5-coder:7b"


@pytest.fixture
def client():
    return OllamaClient()


def mock_response(method, path, status=200, data=None):
    return httpx.Response(
        status_code=status,
        json=data,
        request=httpx.Request(
            method,
            f"http://localhost:11434{path}"
        )
    )


# ==========================================
# HEALTH CHECK
# ==========================================

def test_health_check_success(client, monkeypatch):
    monkeypatch.setattr(
        httpx,
        "get",
        lambda *args, **kwargs: mock_response(
            "GET", "/api/tags", data={"models": []}
        )
    )

    assert client.health_check() is True


def test_health_check_failure(client, monkeypatch):
    def fake_get(*args, **kwargs):
        raise httpx.ConnectError("Serveur indisponible")

    monkeypatch.setattr(httpx, "get", fake_get)

    assert client.health_check() is False


# ==========================================
# LISTE DES MODELES
# ==========================================

def test_list_models(client, monkeypatch):
    monkeypatch.setattr(
        httpx,
        "get",
        lambda *args, **kwargs: mock_response(
            "GET",
            "/api/tags",
            data={
                "models": [
                    {"name": "qwen2.5-coder:7b"},
                    {"name": "bge-m3:567m"}
                ]
            }
        )
    )

    assert client.list_models() == [
        "qwen2.5-coder:7b",
        "bge-m3:567m"
    ]


def test_list_models_error(client, monkeypatch):
    def fake_get(*args, **kwargs):
        raise httpx.ConnectError("Connexion impossible")

    monkeypatch.setattr(httpx, "get", fake_get)

    with pytest.raises(OllamaClientError):
        client.list_models()


# ==========================================
# GENERATION
# ==========================================

def test_generate_success(client, monkeypatch):
    expected_sql = "SELECT * FROM products LIMIT 10;"

    monkeypatch.setattr(
        httpx,
        "post",
        lambda *args, **kwargs: mock_response(
            "POST",
            "/api/generate",
            data={"response": expected_sql}
        )
    )

    result = client.generate("Afficher 10 produits")

    assert result == expected_sql


def test_generate_payload(client, monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)

        return mock_response(
            "POST",
            "/api/generate",
            data={"response": "SELECT 1;"}
        )

    monkeypatch.setattr(httpx, "post", fake_post)

    client.generate(
        prompt="Test SQL",
        system="Expert PostgreSQL"
    )

    payload = captured["json"]

    assert captured["url"] == (
        f"{client.base_url}/api/generate"
    )
    assert payload["model"] == client.model
    assert payload["prompt"] == "Test SQL"
    assert payload["system"] == "Expert PostgreSQL"
    assert payload["stream"] is False
    assert payload["options"]["temperature"] == client.temperature
    assert payload["options"]["num_ctx"] == client.num_ctx
    assert captured["timeout"] == client.timeout


# ==========================================
# PROMPTS INVALIDES
# ==========================================

@pytest.mark.parametrize("prompt", [
    "",
    " ",
    "\n",
    "\t"
])
def test_empty_prompt(client, prompt):
    with pytest.raises(ValueError):
        client.generate(prompt)


# ==========================================
# GESTION DES ERREURS
# ==========================================

def test_generate_timeout(client, monkeypatch):
    def fake_post(*args, **kwargs):
        raise httpx.ReadTimeout("Timeout")

    monkeypatch.setattr(httpx, "post", fake_post)

    with pytest.raises(OllamaClientError):
        client.generate("Test SQL")


def test_generate_connection_error(client, monkeypatch):
    def fake_post(*args, **kwargs):
        raise httpx.ConnectError("Connexion impossible")

    monkeypatch.setattr(httpx, "post", fake_post)

    with pytest.raises(OllamaClientError):
        client.generate("Test SQL")


def test_generate_http_error(client, monkeypatch):
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *args, **kwargs: mock_response(
            "POST",
            "/api/generate",
            status=500,
            data={"error": "Internal server error"}
        )
    )

    with pytest.raises(OllamaClientError):
        client.generate("Test SQL")


# ==========================================
# REPONSES INVALIDES
# ==========================================

@pytest.mark.parametrize("data", [
    {},
    {"response": ""},
    {"response": "   "},
    {"response": None},
    {"response": 123}
])
def test_invalid_response(client, monkeypatch, data):
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *args, **kwargs: mock_response(
            "POST",
            "/api/generate",
            data=data
        )
    )

    with pytest.raises(OllamaClientError):
        client.generate("Test SQL")


def test_invalid_json(client, monkeypatch):
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *args, **kwargs: httpx.Response(
            200,
            content=b"Invalid JSON",
            request=httpx.Request(
                "POST",
                "http://localhost:11434/api/generate"
            )
        )
    )

    with pytest.raises(OllamaClientError):
        client.generate("Test SQL")



# ==========================================
# CHARGEMENT DU MODELE
# ==========================================

def test_warm_up_payload(client, monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)

        return mock_response("POST", "/api/generate", data={})

    monkeypatch.setattr(httpx, "post", fake_post)

    client.warm_up()

    assert captured["json"]["model"] == client.model
    assert captured["json"]["keep_alive"] == client.keep_alive
    assert "prompt" not in captured["json"]
    assert captured["json"]["options"]["num_ctx"] == client.num_ctx
    assert captured["timeout"] == client.load_timeout


def test_generate_keep_alive(client, monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured.update(kwargs)

        return mock_response(
            "POST", "/api/generate", data={"response": "SELECT 1"}
        )

    monkeypatch.setattr(httpx, "post", fake_post)

    client.generate("Test SQL")

    assert captured["json"]["keep_alive"] == client.keep_alive


def test_warm_up_server_error(client, monkeypatch):
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *args, **kwargs: mock_response(
            "POST", "/api/generate", status=500, data={}
        ),
    )

    with pytest.raises(OllamaClientError):
        client.warm_up()


def test_warm_up_timeout(client, monkeypatch):
    def fake_post(*args, **kwargs):
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(httpx, "post", fake_post)

    with pytest.raises(OllamaClientError):
        client.warm_up()


# ==========================================
# TESTS AVEC LE VRAI SERVEUR OLLAMA
# ==========================================

def test_real_server_running(client):
    assert client.health_check(), (
        "Ollama ne répond pas : lance l'application Ollama."
    )


def test_real_model_configured():
    assert os.getenv("OLLAMA_MODEL") == EXPECTED_MODEL, (
        f"Dans backend/.env : OLLAMA_MODEL={EXPECTED_MODEL}"
    )


def test_real_model_installed(client):
    assert EXPECTED_MODEL in client.list_models(), (
        f"Modèle absent : ollama pull {EXPECTED_MODEL}"
    )


def test_real_warm_up(client):
    # Charge le modèle en mémoire (peut prendre plusieurs minutes).
    client.warm_up()


def test_real_generation(client):
    answer = client.generate(
        "Write a PostgreSQL query that counts the rows "
        "of the table products. Return only the SQL."
    ).lower()

    assert "select" in answer
    assert "products" in answer
