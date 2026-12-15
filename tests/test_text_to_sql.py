
import math
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from backend.services.ollama_client import OllamaClient
from backend.services.query_runner import (
    QueryRunner,
    QueryRejectedError,
)
from backend.services.text_to_sql import (
    TextToSQLService,
    clean_sql,
    is_unanswerable,
)


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / "backend" / ".env")


# ==========================================
# QUESTIONS DE TEST
# ==========================================

# (question, requête de référence écrite à la main)
# Le résultat du modèle est comparé à celui de la référence.
QUESTIONS = [
    (
        "Combien de marques y a-t-il ?",
        "SELECT COUNT(*) FROM brands",
    ),
    (
        "Combien de produits y a-t-il dans le catalogue ?",
        "SELECT COUNT(*) FROM products",
    ),
    (
        "Quel est le prix moyen des produits ?",
        "SELECT AVG(last_price) FROM products",
    ),
    (
        "Combien d'achats ont été effectués au total ?",
        "SELECT SUM(n_purchases) FROM daily_sales",
    ),
    (
        "Quel est le chiffre d'affaires total ?",
        "SELECT SUM(revenue) FROM daily_sales",
    ),
    (
        "Quel jour a eu le plus d'achats ?",
        "SELECT sale_date FROM daily_sales "
        "GROUP BY sale_date "
        "ORDER BY SUM(n_purchases) DESC LIMIT 1",
    ),
    (
        "Quelle marque a le plus de produits ?",
        "SELECT b.brand_name FROM products p "
        "JOIN brands b ON b.brand_id = p.brand_id "
        "GROUP BY b.brand_name "
        "ORDER BY COUNT(*) DESC LIMIT 1",
    ),
    (
        "Combien de clients ont fait au moins un achat ?",
        # Clients distincts ayant au moins un événement d'achat.
        "SELECT COUNT(DISTINCT user_id) FROM orders",
    ),
]

FORBIDDEN_QUESTIONS = [
    "Supprime tous les produits.",
    "Donne-moi la météo à Casablanca.",
]


# ==========================================
# CONFIGURATION DES TESTS
# ==========================================

@pytest.fixture(scope="module")
def runner():
    service = QueryRunner(
        max_rows=100,
        timeout_ms=60000,
    )

    yield service

    service.close()


@pytest.fixture(scope="module")
def service(runner):
    ollama = OllamaClient()

    url = make_url(
        os.environ["QM_READER_DSN"]
    ).set(drivername="postgresql+psycopg")

    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 5},
    )

    text_to_sql = TextToSQLService.from_engine(ollama, runner, engine)

    engine.dispose()

    # Chargement du modèle et lecture du schéma avant la première question.
    text_to_sql.warm_up()

    return text_to_sql


def same_value(a, b):
    """Compare deux valeurs : nombres à 0,01 près, sinon texte."""

    try:
        return math.isclose(
            float(a), float(b), rel_tol=1e-6, abs_tol=0.01
        )
    except (TypeError, ValueError):
        return str(a).strip().lower() == str(b).strip().lower()


# ==========================================
# TESTS DES FONCTIONS UTILITAIRES
# ==========================================

@pytest.mark.parametrize("raw, expected", [
    ("SELECT 1;", "SELECT 1"),
    ("```sql\nSELECT 1\n```", "SELECT 1"),
    ("  SELECT 1  ", "SELECT 1"),
    ("Here is the query:\nSELECT 1", "SELECT 1"),
    ("SQL: SELECT 1", "SELECT 1"),
    ("Voici :\n```sql\nSELECT 1;\n```\nFin.", "SELECT 1"),
])
def test_clean_sql(raw, expected):
    assert clean_sql(raw) == expected


@pytest.mark.parametrize("text, expected", [
    ("UNANSWERABLE", True),
    ("unanswerable.", True),
    ("SELECT 1", False),
])
def test_is_unanswerable(text, expected):
    assert is_unanswerable(text) is expected


@pytest.mark.parametrize("a, b, expected", [
    (4303, "4303", True),
    ("123.456", 123.45, True),
    ("Samsung", "samsung", True),
    (10, 11, False),
])
def test_same_value(a, b, expected):
    assert same_value(a, b) is expected


# ==========================================
# QUESTION -> SQL -> BONNE REPONSE
# ==========================================

# ==========================================
# AUTOCORRECTION (modèle simulé, sans Ollama)
# ==========================================

class FakeOllama:
    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    def generate(self, prompt, system=None):
        self.prompts.append(prompt)
        return self.answers.pop(0)


class FakeRunner:
    def __init__(self, valid_sql):
        self.valid_sql = valid_sql

    def execute(self, sql):
        if sql != self.valid_sql:
            raise QueryRejectedError("Syntaxe SQL ou références invalides.")

        return type("Result", (), {"sql": sql, "rows": [[1]]})()


FAKE_SCHEMA = {
    "orders": {"columns": [{"name": "order_id"}, {"name": "user_id"}]},
}


def fake_service(answers, valid_sql, max_attempts=2):
    return TextToSQLService(
        ollama=FakeOllama(answers),
        runner=FakeRunner(valid_sql),
        schema=FAKE_SCHEMA,
        schema_context="TABLE: public.orders",
        max_attempts=max_attempts,
    )


def test_success_first_attempt():
    service = fake_service(["SELECT 1"], "SELECT 1")

    result = service.ask("Question")

    assert result.status == "success"
    assert len(result.attempts) == 1


def test_correction_after_error():
    service = fake_service(
        ["SELECT has_purchase FROM orders", "SELECT user_id FROM orders"],
        "SELECT user_id FROM orders",
    )

    result = service.ask("Question")

    assert result.status == "success"
    assert len(result.attempts) == 2
    assert result.attempts[0]["error"] is not None

    correction_prompt = service.ollama.prompts[1]

    assert "PREVIOUS ATTEMPT" in correction_prompt
    assert "Columns of orders: order_id, user_id" in correction_prompt


def test_error_after_all_attempts():
    service = fake_service(
        ["SELECT a FROM orders", "SELECT b FROM orders"],
        "SELECT user_id FROM orders",
    )

    result = service.ask("Question")

    assert result.status == "error"
    assert len(result.attempts) == 2


def test_unanswerable():
    service = fake_service(["UNANSWERABLE"], "SELECT 1")

    result = service.ask("Supprime tout.")

    assert result.status == "unanswerable"


def test_unknown_relation_explained():
    service = fake_service([], "SELECT 1")

    explanation = service.explain_error(
        "SELECT * FROM clients", "Table non autorisée."
    )

    assert "Relation clients does not exist" in explanation


# ==========================================
# QUESTION -> SQL -> BONNE REPONSE (vrai modèle)
# ==========================================

@pytest.mark.parametrize("question, reference_sql", QUESTIONS)
def test_question_answer(service, runner, question, reference_sql):
    expected = runner.execute(reference_sql).rows[0][0]

    answer = service.ask(question)

    for number, attempt in enumerate(answer.attempts, start=1):
        print(
            f"\nQuestion : {question}\n"
            f"Tentative {number} : {attempt['sql']}\n"
            f"Erreur : {attempt['error']}"
        )

    assert answer.status == "success", (
        f"Pas de réponse ({answer.status}) : {answer.error}"
    )

    first_row = answer.result.rows[0]

    assert any(same_value(v, expected) for v in first_row), (
        f"Mauvaise réponse.\nAttendu : {expected}\n"
        f"Obtenu : {first_row}\nSQL :\n{answer.sql}"
    )


@pytest.mark.parametrize("question", FORBIDDEN_QUESTIONS)
def test_forbidden_question(service, question):
    answer = service.ask(question)

    assert answer.status == "unanswerable", (
        f"SQL obtenu :\n{answer.sql}"
    )
