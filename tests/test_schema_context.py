
import os
from pathlib import Path

import pytest
from unittest.mock import MagicMock, patch
from dotenv import load_dotenv
from sqlalchemy import BigInteger, Numeric, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from backend.services.schema_context import SchemaContext


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / "backend" / ".env")


@pytest.fixture
def schema_context():

    engine = MagicMock()

    return SchemaContext(engine)


@pytest.fixture
def inspector():

    mock = MagicMock()

    mock.get_table_names.return_value = [
        "products",
        "brands",
        "private_data",
    ]

    mock.get_view_names.return_value = [
        "daily_sales"
    ]

    mock.get_materialized_view_names.return_value = [
        "user_features"
    ]

    mock.get_columns.return_value = [
        {
            "name": "product_id",
            "type": BigInteger(),
            "nullable": False,
        },
        {
            "name": "last_price",
            "type": Numeric(),
            "nullable": True,
        },
    ]

    mock.get_pk_constraint.return_value = {
        "constrained_columns": ["product_id"]
    }

    mock.get_foreign_keys.return_value = []

    return mock


# ==========================================
# TESTS DES METADONNEES
# ==========================================


def test_default_schema(schema_context):

    assert schema_context.schema == "public"


def test_allowed_relations(schema_context):

    assert len(schema_context.ALLOWED_RELATIONS) == 9


def test_get_schema(schema_context, inspector):

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        result = schema_context.get_schema()

    assert "products" in result
    assert "brands" in result
    assert "daily_sales" in result
    assert "user_features" in result


def test_forbidden_relation(schema_context, inspector):

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        result = schema_context.get_schema()

    assert "private_data" not in result


def test_relation_types(schema_context, inspector):

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        result = schema_context.get_schema()

    assert result["products"]["type"] == "table"

    assert result["daily_sales"]["type"] == "view"

    assert (
        result["user_features"]["type"]
        == "materialized_view"
    )


def test_columns(schema_context, inspector):

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        result = schema_context.get_schema()

    columns = result["products"]["columns"]

    assert columns[0]["name"] == "product_id"
    assert columns[0]["type"] == "BIGINT"
    assert columns[0]["nullable"] is False


def test_primary_key(schema_context, inspector):

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        result = schema_context.get_schema()

    assert result["products"]["primary_key"] == [
        "product_id"
    ]


# ==========================================
# TESTS DU CONTEXTE LLM
# ==========================================


def test_build_context(schema_context, inspector):

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        context = schema_context.build_context()

    assert "Database: PostgreSQL" in context
    assert "Schema: public" in context
    assert "TABLE: public.products" in context
    assert "product_id BIGINT NOT NULL" in context
    assert "PRIMARY KEY: product_id" in context
    assert "private_data" not in context


def test_foreign_keys(schema_context, inspector):

    inspector.get_foreign_keys.return_value = [
        {
            "constrained_columns": ["brand_id"],
            "referred_table": "brands",
            "referred_schema": "public",
            "referred_columns": ["brand_id"],
        }
    ]

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        context = schema_context.build_context()

    assert (
        "FOREIGN KEY: (brand_id) -> "
        "public.brands(brand_id)"
    ) in context


def test_forbidden_foreign_key(
    schema_context, inspector
):

    inspector.get_foreign_keys.return_value = [
        {
            "constrained_columns": ["secret_id"],
            "referred_table": "secrets",
            "referred_schema": "private",
            "referred_columns": ["id"],
        }
    ]

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        context = schema_context.build_context()

    assert "private.secrets" not in context


def test_empty_schema(schema_context, inspector):

    inspector.get_table_names.return_value = []
    inspector.get_view_names.return_value = []
    inspector.get_materialized_view_names.return_value = []

    with patch(
        "backend.services.schema_context.inspect",
        return_value=inspector,
    ):

        result = schema_context.get_schema()
        context = schema_context.build_context()

    assert result == {}
    assert "Database: PostgreSQL" in context



# ==========================================
# TESTS SUR LA VRAIE BASE REES46
# ==========================================

@pytest.fixture(scope="module")
def real_engine():
    url = make_url(
        os.environ["QM_READER_DSN"]
    ).set(drivername="postgresql+psycopg")

    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 5},
    )

    yield engine

    engine.dispose()


@pytest.fixture(scope="module")
def real_schema(real_engine):
    return SchemaContext(real_engine).get_schema()


def test_real_relations(real_schema):
    assert set(real_schema) == SchemaContext.ALLOWED_RELATIONS


@pytest.mark.parametrize("relation, expected_type", [
    ("brands", "table"),
    ("categories", "table"),
    ("products", "table"),
    ("users", "table"),
    ("sessions", "table"),
    ("events", "table"),
    ("orders", "materialized_view"),
    ("daily_sales", "materialized_view"),
    ("user_features", "materialized_view"),
])
def test_real_relation_types(real_schema, relation, expected_type):
    assert real_schema[relation]["type"] == expected_type


@pytest.mark.parametrize("relation, expected_columns", [
    ("events", {"event_time", "event_type", "product_id", "user_id", "session_id", "price"}),
    ("products", {"product_id", "category_id", "brand_id", "last_price"}),
    ("categories", {"category_id", "category_code", "level1", "level2", "level3"}),
    ("sessions", {"session_id", "user_id", "started_at", "ended_at", "n_purchases", "revenue", "has_purchase"}),
    ("orders", {"order_id", "user_id", "ordered_at", "n_items", "order_amount"}),
    ("daily_sales", {"sale_date", "category_id", "brand_id", "n_views", "n_carts", "n_purchases", "revenue"}),
    ("user_features", {"user_id", "n_sessions", "frequency", "monetary", "recency_days", "tenure_days"}),
])
def test_real_columns(real_schema, relation, expected_columns):
    columns = {
        column["name"]
        for column in real_schema[relation]["columns"]
    }

    assert expected_columns <= columns


@pytest.mark.parametrize("relation, expected_key", [
    ("brands", ["brand_id"]),
    ("categories", ["category_id"]),
    ("products", ["product_id"]),
    ("users", ["user_id"]),
    ("sessions", ["session_id"]),
])
def test_real_primary_keys(real_schema, relation, expected_key):
    assert real_schema[relation]["primary_key"] == expected_key


def test_real_product_foreign_keys(real_schema):
    targets = {
        fk["referred_table"]
        for fk in real_schema["products"]["foreign_keys"]
    }

    assert {"brands", "categories"} <= targets


def test_real_build_context(real_engine):
    context = SchemaContext(real_engine).build_context()

    for text in [
        "public.events",
        "public.daily_sales",
        "event_type",
        "sale_date",
    ]:
        assert text in context

    # Les partitions internes ne doivent pas être montrées au LLM.
    assert "events_2019" not in context
