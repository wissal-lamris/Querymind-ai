
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from dotenv import load_dotenv

from backend.services.query_runner import (
    QueryRunner,
    QueryRejectedError,
    QueryExecutionError,
    serialize_value,
)


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / "backend" / ".env")


@pytest.fixture
def runner():
    service = QueryRunner(
        max_rows=10,
        timeout_ms=5000,
    )

    yield service

    service.close()


# ==========================================
# TESTS DE CONNEXION ET D'EXECUTION
# ==========================================

def test_database_connection(runner):
    result = runner.execute(
        "SELECT 1 AS test"
    )

    assert result.rows == [[1]]
    assert result.row_count == 1


def test_select_products(runner):
    result = runner.execute(
        "SELECT * FROM products LIMIT 5"
    )

    assert "product_id" in result.columns
    assert result.row_count <= 5


def test_count_products(runner):
    result = runner.execute(
        "SELECT COUNT(*) AS total FROM products"
    )

    assert result.row_count == 1
    assert result.rows[0][0] >= 0


def test_execution_time(runner):
    result = runner.execute(
        "SELECT 1 AS test"
    )

    assert result.execution_time_ms >= 0


def test_column_metadata(runner):
    result = runner.execute(
        "SELECT product_id FROM products LIMIT 1"
    )

    assert len(result.columns) == 1
    assert len(result.column_types) == 1


# ==========================================
# TESTS DE LIMITATION
# ==========================================

def test_max_rows(runner):
    result = runner.execute(
        "SELECT * FROM products LIMIT 500"
    )

    assert result.row_count <= 10
    assert "LIMIT 10" in result.sql.upper()


def test_small_limit(runner):
    result = runner.execute(
        "SELECT * FROM products LIMIT 2"
    )

    assert result.row_count <= 2


# ==========================================
# TESTS DE SECURITE
# ==========================================

@pytest.mark.parametrize("sql", [
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM pg_catalog.pg_user",
    "SELECT * FROM unknown_table",
    "SELECT pg_sleep(10)",
    "SELECT * FROM products; SELECT * FROM users",
    "SELECT unknown_column FROM products",
])
def test_rejected_queries(runner, sql):

    with pytest.raises(QueryRejectedError):
        runner.execute(sql)


# ==========================================
# TESTS DE SERIALISATION
# ==========================================

@pytest.mark.parametrize("value, expected", [
    (None, None),
    (42, 42),
    (True, True),
    ("QueryMind", "QueryMind"),
    (Decimal("19.99"), "19.99"),
    (date(2026, 12, 11), "2026-12-11"),
    (float("inf"), None),
    (float("nan"), None),
])
def test_serialization(value, expected):

    assert serialize_value(value) == expected


def test_invalid_max_rows():
    with pytest.raises(ValueError):
        QueryRunner(max_rows=0)


def test_invalid_timeout():
    with pytest.raises(ValueError):
        QueryRunner(timeout_ms=0)



# ==========================================
# TESTS SUR LA BASE REES46 COMPLETE
# ==========================================

# Chiffres de référence après le chargement complet
# (octobre + novembre 2019).
NB_BRANDS = 4303
NB_CATEGORIES = 691
NB_PRODUCTS = 206876
NB_USERS = 5316649
NB_VIEWS = 104335509
NB_CARTS = 3955446
NB_PURCHASES = 1659788

ALL_RELATIONS = [
    "brands",
    "categories",
    "products",
    "users",
    "sessions",
    "events",
    "orders",
    "daily_sales",
    "user_features",
]


@pytest.fixture(scope="module")
def full_runner():
    # Délai plus long : certaines tables dépassent 100 millions de lignes.
    service = QueryRunner(
        max_rows=100,
        timeout_ms=60000,
    )

    yield service

    service.close()


@pytest.mark.parametrize("relation", ALL_RELATIONS)
def test_all_relations_readable(full_runner, relation):
    result = full_runner.execute(
        f"SELECT * FROM {relation} LIMIT 1"
    )

    assert result.row_count == 1
    assert len(result.columns) > 0


@pytest.mark.parametrize("relation, expected", [
    ("brands", NB_BRANDS),
    ("categories", NB_CATEGORIES),
    ("products", NB_PRODUCTS),
    ("users", NB_USERS),
    ("user_features", NB_USERS),
])
def test_row_counts(full_runner, relation, expected):
    result = full_runner.execute(
        f"SELECT COUNT(*) AS total FROM {relation}"
    )

    assert result.rows == [[expected]]


def test_daily_sales_totals(full_runner):
    result = full_runner.execute(
        "SELECT SUM(n_views) AS views, "
        "SUM(n_carts) AS carts, "
        "SUM(n_purchases) AS purchases "
        "FROM daily_sales"
    )

    views, carts, purchases = (
        int(value) for value in result.rows[0]
    )

    assert views == NB_VIEWS
    assert carts == NB_CARTS
    assert purchases == NB_PURCHASES


def test_data_period(full_runner):
    result = full_runner.execute(
        "SELECT MIN(sale_date) AS first_day, "
        "MAX(sale_date) AS last_day "
        "FROM daily_sales"
    )

    assert result.rows == [["2019-10-01", "2019-11-30"]]


def test_orders_contain_all_purchases(full_runner):
    result = full_runner.execute(
        "SELECT SUM(n_items) AS items FROM orders"
    )

    assert int(result.rows[0][0]) == NB_PURCHASES


def test_event_types(full_runner):
    # Une heure de données suffit (index sur event_time).
    result = full_runner.execute(
        "SELECT DISTINCT event_type FROM events "
        "WHERE event_time >= '2019-10-01 00:00:00+00' "
        "AND event_time < '2019-10-01 01:00:00+00'"
    )

    types = {row[0] for row in result.rows}

    assert types
    assert types <= {"view", "cart", "purchase"}


def test_products_brands_join(full_runner):
    result = full_runner.execute(
        "SELECT b.brand_name, COUNT(*) AS nb_products "
        "FROM products p "
        "JOIN brands b ON b.brand_id = p.brand_id "
        "GROUP BY b.brand_name "
        "ORDER BY nb_products DESC LIMIT 5"
    )

    assert result.row_count == 5
    assert result.columns == ["brand_name", "nb_products"]


def test_sessions_consistency(full_runner):
    result = full_runner.execute(
        "SELECT n_events, n_views, n_carts, n_purchases, "
        "has_purchase, started_at, ended_at "
        "FROM sessions LIMIT 100"
    )

    for (n_events, n_views, n_carts, n_purchases,
         has_purchase, started_at, ended_at) in result.rows:

        assert n_events >= n_views + n_carts + n_purchases
        assert has_purchase == (n_purchases > 0)
        assert started_at <= ended_at


def test_max_rows_on_events(full_runner):
    result = full_runner.execute("SELECT * FROM events")

    assert result.row_count == full_runner.max_rows
