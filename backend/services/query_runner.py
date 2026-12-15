
import os
from dataclasses import dataclass
from time import perf_counter
from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID
import math

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool
from psycopg.conninfo import conninfo_to_dict

from .sql_guard import SQLGuard


# ==========================================================
# 1. EXCEPTIONS
# ==========================================================

class QueryExecutionError(Exception):
    pass


class QueryRejectedError(QueryExecutionError):
    pass


# ==========================================================
# 2. STRUCTURE DU RESULTAT
# ==========================================================

@dataclass
class QueryResult:
    sql: str
    columns: list[str]
    column_types: list[str]
    rows: list[list]
    row_count: int
    execution_time_ms: float


# ==========================================================
# 3. SERIALISATION JSON
# ==========================================================

def serialize_value(value):

    if value is None:
        return None

    if isinstance(value, (datetime, date, time)):
        return value.isoformat()

    if isinstance(value, Decimal):
        return str(value)

    if isinstance(value, UUID):
        return str(value)

    if isinstance(value, float):
        return value if math.isfinite(value) else None

    if isinstance(value, (str, int, bool)):
        return value

    if isinstance(value, (list, tuple)):
        return [serialize_value(v) for v in value]

    if isinstance(value, dict):
        return {
            str(k): serialize_value(v)
            for k, v in value.items()
        }

    return str(value)


# ==========================================================
# 4. QUERY RUNNER
# ==========================================================

class QueryRunner:

    def __init__(
        self,
        dsn: str | None = None,
        max_rows: int | None = None,
        timeout_ms: int | None = None,
    ):

        self.dsn = dsn or os.getenv("QM_READER_DSN")

        if not self.dsn:
            raise QueryExecutionError(
                "Connexion PostgreSQL non configurée."
            )

        self.max_rows = (
            max_rows if max_rows is not None
            else int(os.getenv("QM_SQL_MAX_ROWS", "1000"))
        )

        self.timeout_ms = (
            timeout_ms if timeout_ms is not None
            else int(os.getenv("QM_SQL_TIMEOUT_MS", "5000"))
        )

        if not 1 <= self.max_rows <= 10000:
            raise ValueError("Limite de lignes invalide.")

        if not 1 <= self.timeout_ms <= 60000:
            raise ValueError("Timeout invalide.")

        self.guard = SQLGuard(
            max_rows=self.max_rows
        )

        # Compatibilité avec les DSN PostgreSQL
        # sous forme d'URL ou de paramètres libpq.
        try:
            if self.dsn.startswith("postgresql+"):
                url = make_url(self.dsn)
                url = url.set(drivername="postgresql+psycopg")

                self.engine = create_engine(
                    url,
                    poolclass=NullPool,
                    connect_args={"connect_timeout": 5},
                    hide_parameters=True,
                )
            else:
                params = conninfo_to_dict(self.dsn)
                params["connect_timeout"] = 5

                self.engine = create_engine(
                    "postgresql+psycopg://",
                    connect_args=params,
                    poolclass=NullPool,
                    hide_parameters=True,
                )

        except Exception:
            raise QueryExecutionError(
                "Configuration PostgreSQL invalide."
            ) from None

    # ------------------------------------------------------
    # Execution securisee
    # ------------------------------------------------------

    def execute(self, sql: str) -> QueryResult:

        validation = self.guard.validate(sql)

        if not validation.valid or not validation.sql:
            raise QueryRejectedError(
                validation.error or "Requête refusée."
            )

        safe_sql = validation.sql

        start = perf_counter()

        try:
            with self.engine.connect() as connection:

                with connection.begin():

                    connection.exec_driver_sql(
                        "SET TRANSACTION READ ONLY"
                    )

                    connection.exec_driver_sql(
                        "SET LOCAL search_path TO pg_catalog"
                    )

                    connection.exec_driver_sql(
                        f"SET LOCAL statement_timeout = "
                        f"'{self.timeout_ms}ms'"
                    )

                    connection.exec_driver_sql(
                        "SET LOCAL lock_timeout = '1000ms'"
                    )

                    result = connection.exec_driver_sql(
                        safe_sql
                    )

                    columns = list(result.keys())

                    # Les types sont représentés par
                    # les identifiants PostgreSQL (OID).
                    column_types = [
                        str(column.type_code)
                        for column in result.cursor.description
                    ]

                    records = result.fetchmany(
                        self.max_rows
                    )

                    rows = [
                        [
                            serialize_value(value)
                            for value in record
                        ]
                        for record in records
                    ]

                    result.close()

                duration = (
                    perf_counter() - start
                ) * 1000

                return QueryResult(
                    sql=safe_sql,
                    columns=columns,
                    column_types=column_types,
                    rows=rows,
                    row_count=len(rows),
                    execution_time_ms=round(duration, 2),
                )

        except SQLAlchemyError as exc:

            original = getattr(exc, "orig", None)
            sqlstate = getattr(original, "sqlstate", None)

            if sqlstate == "57014":
                raise QueryExecutionError(
                    "Temps maximal d'exécution dépassé."
                ) from None

            if sqlstate == "42501":
                raise QueryExecutionError(
                    "Permissions PostgreSQL insuffisantes."
                ) from None

            raise QueryExecutionError(
                "Impossible d'exécuter la requête SQL."
            ) from None

    def close(self):
        self.engine.dispose()
