
import pytest

from backend.services.sql_guard import SQLGuard


@pytest.fixture
def guard():
    return SQLGuard(max_rows=1000)


# ==========================================================
# REQUETES AUTORISEES
# ==========================================================

@pytest.mark.parametrize("sql", [
    "SELECT * FROM products",

    "SELECT product_id, last_price FROM products",

    "SELECT COUNT(*) FROM events",

    "SELECT SUM(revenue) FROM daily_sales",

    "SELECT AVG(last_price) FROM products",

    """
    SELECT b.brand_name, COUNT(*) AS total
    FROM products p
    JOIN brands b ON p.brand_id = b.brand_id
    GROUP BY b.brand_name
    """,

    """
    SELECT sale_date, SUM(revenue) AS total
    FROM daily_sales
    GROUP BY sale_date
    ORDER BY sale_date
    """,

    """
    WITH sales AS (
        SELECT sale_date, revenue FROM daily_sales
    )
    SELECT * FROM sales
    """,

    """
    SELECT product_id
    FROM products
    WHERE last_price > (
        SELECT AVG(last_price) FROM products
    )
    """,
])
def test_allowed_queries(guard, sql):

    result = guard.validate(sql)

    assert result.valid is True, result.error
    assert result.sql is not None


# ==========================================================
# REQUETES INTERDITES
# ==========================================================

@pytest.mark.parametrize("sql", [
    "",

    "DROP TABLE products",

    "DELETE FROM users",

    "UPDATE products SET last_price = 0",

    "INSERT INTO brands VALUES (1, 'test')",

    "TRUNCATE TABLE events",

    "CREATE TABLE test (id INT)",

    "ALTER TABLE products ADD COLUMN test TEXT",

    "SELECT * FROM products; SELECT * FROM users",

    "SELECT * FROM unknown_table",

    "SELECT unknown_column FROM products",

    "SELECT * FROM pg_catalog.pg_user",

    "SELECT * FROM information_schema.tables",

    "SELECT pg_sleep(10)",

    "SELECT pg_read_file('/etc/passwd')",

    "SELECT * INTO test FROM products",

    "SELECT * FROM products FOR UPDATE",

    """
    WITH deleted AS (
        DELETE FROM products RETURNING *
    )
    SELECT * FROM deleted
    """,

    "SELECT FROM",

    "SELECT * FROM products LIMIT -1",
])
def test_forbidden_queries(guard, sql):

    result = guard.validate(sql)

    assert result.valid is False
    assert result.error is not None


# ==========================================================
# TESTS DES LIMITES
# ==========================================================

def test_default_limit(guard):

    result = guard.validate(
        "SELECT * FROM products"
    )

    assert result.valid, result.error
    assert "LIMIT 1000" in result.sql.upper()


def test_excessive_limit(guard):

    result = guard.validate(
        "SELECT * FROM products LIMIT 50000"
    )

    assert result.valid, result.error
    assert "LIMIT 1000" in result.sql.upper()


def test_preserve_small_limit(guard):

    result = guard.validate(
        "SELECT * FROM products LIMIT 10"
    )

    assert result.valid, result.error
    assert result.sql.upper().endswith("LIMIT 10")


# ==========================================================
# REQUETES REALISTES (WHERE avec AND / OR)
# ==========================================================

@pytest.mark.parametrize("sql", [
    "SELECT * FROM products WHERE brand_id = 1 AND category_id = 2",
    "SELECT * FROM products WHERE brand_id = 1 OR brand_id = 2",
    """
    SELECT * FROM products
    WHERE (brand_id = 1 OR brand_id = 2)
    AND last_price > 100
    """,
    """
    SELECT c.level1, SUM(d.revenue) AS total
    FROM daily_sales d
    JOIN categories c ON c.category_id = d.category_id
    WHERE d.sale_date >= '2019-11-01'
    AND d.sale_date < '2019-12-01'
    GROUP BY c.level1
    """,
    """
    SELECT event_type, COUNT(*) AS total
    FROM events
    WHERE event_time >= '2019-10-01'
    AND event_time < '2019-10-02'
    GROUP BY event_type
    """,
    """
    SELECT b.brand_name, SUM(d.revenue) AS total
    FROM daily_sales d
    JOIN brands b ON b.brand_id = d.brand_id
    AND b.brand_name = 'samsung'
    GROUP BY b.brand_name
    """,
    """
    SELECT sale_date,
           100.0 * SUM(n_purchases) / NULLIF(SUM(n_views), 0) AS conversion
    FROM daily_sales
    GROUP BY sale_date
    ORDER BY conversion DESC
    """,
    """
    SELECT user_id, monetary
    FROM user_features
    WHERE frequency > 0 AND recency_days < 7
    ORDER BY monetary DESC
    LIMIT 10
    """,
])
def test_allowed_realistic_queries(guard, sql):

    result = guard.validate(sql)

    assert result.valid is True, result.error
    assert result.sql is not None


# ==========================================================
# ATTAQUES CACHEES DANS UN AND / OR
# ==========================================================

@pytest.mark.parametrize("sql", [
    "SELECT * FROM products WHERE brand_id = 1 AND pg_sleep(5) IS NULL",
    """
    SELECT * FROM products
    WHERE brand_id = 1
    OR 1 IN (SELECT 1 FROM pg_catalog.pg_user)
    """,
    """
    SELECT * FROM products
    WHERE brand_id = 1
    AND category_id IN (SELECT category_id FROM unknown_table)
    """,
    "SELECT * FROM products WHERE brand_id = 1 OR unknown_column = 2",
])
def test_forbidden_queries_with_and_or(guard, sql):

    result = guard.validate(sql)

    assert result.valid is False
    assert result.error is not None
