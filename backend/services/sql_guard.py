
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope


# ==========================================================
# 1. CONFIGURATION DU SCHEMA REES46
# ==========================================================

ALLOWED_SCHEMA = {
    "public": {
        "categories": {
            "category_id": "BIGINT",
            "category_code": "TEXT",
            "level1": "TEXT",
            "level2": "TEXT",
            "level3": "TEXT",
        },
        "brands": {
            "brand_id": "INT",
            "brand_name": "TEXT",
        },
        "products": {
            "product_id": "BIGINT",
            "category_id": "BIGINT",
            "brand_id": "INT",
            "last_price": "DECIMAL",
        },
        "users": {
            "user_id": "BIGINT",
            "first_seen": "TIMESTAMPTZ",
            "last_seen": "TIMESTAMPTZ",
        },
        "sessions": {
            "session_id": "BIGINT",
            "user_session": "TEXT",
            "user_id": "BIGINT",
            "started_at": "TIMESTAMPTZ",
            "ended_at": "TIMESTAMPTZ",
            "n_events": "INT",
            "n_views": "INT",
            "n_carts": "INT",
            "n_purchases": "INT",
            "revenue": "DECIMAL",
            "has_purchase": "BOOLEAN",
        },
        "events": {
            "event_time": "TIMESTAMPTZ",
            "event_type": "TEXT",
            "product_id": "BIGINT",
            "user_id": "BIGINT",
            "session_id": "BIGINT",
            "price": "DECIMAL",
        },
        "orders": {
            "order_id": "BIGINT",
            "user_id": "BIGINT",
            "ordered_at": "TIMESTAMPTZ",
            "n_items": "BIGINT",
            "order_amount": "DECIMAL",
        },
        "daily_sales": {
            "sale_date": "DATE",
            "category_id": "BIGINT",
            "brand_id": "INT",
            "n_views": "BIGINT",
            "n_carts": "BIGINT",
            "n_purchases": "BIGINT",
            "revenue": "DECIMAL",
        },
        "user_features": {
            "user_id": "BIGINT",
            "n_sessions": "BIGINT",
            "n_views": "BIGINT",
            "n_carts": "BIGINT",
            "frequency": "BIGINT",
            "monetary": "DECIMAL",
            "recency_days": "DECIMAL",
            "tenure_days": "DECIMAL",
        },
    }
}


# ==========================================================
# 2. POLITIQUE DE SECURITE
# ==========================================================

ALLOWED_FUNCTIONS = {
    "COUNT",
    "SUM",
    "AVG",
    "MIN",
    "MAX",
    "ROUND",
    "ABS",
    "COALESCE",
    "NULLIF",
    "LOWER",
    "UPPER",
    "LENGTH",
    "DATE_TRUNC",
    "TIMESTAMP_TRUNC",
    "EXTRACT",
    "CAST",
    "CASE",
    "IF",
    "ROW_NUMBER",
    "RANK",
    "DENSE_RANK",
    "LAG",
    "LEAD",
}

FORBIDDEN_NODES = {
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Create",
    "Alter",
    "TruncateTable",
    "Merge",
    "Command",
    "Copy",
    "Grant",
    "Revoke",
    "Transaction",
    "Commit",
    "Rollback",
    "Set",
    "Use",
    "Into",
    "Lock",
    "Execute",
    "Call",
    "Placeholder",
    "Parameter",
    "TableSample",
}


# ==========================================================
# 3. RESULTAT DE VALIDATION
# ==========================================================

@dataclass
class ValidationResult:
    valid: bool
    sql: str | None = None
    error: str | None = None


class SQLValidationError(Exception):
    pass


# ==========================================================
# 4. SERVICE SQL GUARD
# ==========================================================

class SQLGuard:

    def __init__(self, max_rows: int = 1000):

        if not 1 <= max_rows <= 10000:
            raise ValueError("Limite de lignes invalide.")

        self.max_rows = max_rows

    def validate(self, sql: str) -> ValidationResult:

        try:
            if not sql or not sql.strip():
                raise SQLValidationError("Requête SQL vide.")

            if len(sql) > 20000:
                raise SQLValidationError("Requête SQL trop longue.")

            statements = sqlglot.parse(
                sql,
                read="postgres",
            )

            if len(statements) != 1 or statements[0] is None:
                raise SQLValidationError(
                    "Une seule instruction SQL est autorisée."
                )

            tree = statements[0]

            self._check_statement(tree)
            self._check_nodes(tree)
            self._check_functions(tree)
            self._check_tables(tree)

            # Validation et résolution des colonnes et alias
            tree = qualify(
                tree,
                dialect="postgres",
                schema=ALLOWED_SCHEMA,
                db="public",
                validate_qualify_columns=True,
                expand_stars=True,
                allow_partial_qualification=False,
            )

            # Vérification après transformation
            self._check_nodes(tree)
            self._check_functions(tree)
            self._check_tables(tree)

            tree = self._apply_limit(tree)

            return ValidationResult(
                valid=True,
                sql=tree.sql(dialect="postgres"),
            )

        except SQLValidationError as exc:
            return ValidationResult(
                valid=False,
                error=str(exc),
            )

        except sqlglot.errors.SqlglotError:
            return ValidationResult(
                valid=False,
                error="Syntaxe SQL ou références invalides.",
            )

    # ------------------------------------------------------
    # Validation du type de requête
    # ------------------------------------------------------

    def _check_statement(self, tree):

        if not isinstance(tree, (exp.Select, exp.SetOperation)):
            raise SQLValidationError(
                "Seules les requêtes SELECT sont autorisées."
            )

    # ------------------------------------------------------
    # Analyse récursive de l'AST
    # ------------------------------------------------------

    def _check_nodes(self, tree):

        for node in tree.walk():

            if type(node).__name__ in FORBIDDEN_NODES:
                raise SQLValidationError(
                    "Opération SQL non autorisée."
                )

            if isinstance(node, exp.With) and node.args.get("recursive"):
                raise SQLValidationError(
                    "Les CTE récursives ne sont pas autorisées."
                )

    # ------------------------------------------------------
    # Validation des fonctions SQL
    # ------------------------------------------------------

    def _check_functions(self, tree):

        for function in tree.find_all(exp.Func):

            # AND / OR sont des opérateurs logiques, pas des fonctions.
            if isinstance(function, exp.Connector):
                continue

            if isinstance(function, exp.Anonymous):
                name = function.name.upper()
            else:
                name = function.sql_name().upper()

            if isinstance(function.parent, exp.Dot):
                raise SQLValidationError(
                    "Fonction qualifiée non autorisée."
                )

            if name not in ALLOWED_FUNCTIONS:
                raise SQLValidationError(
                    f"Fonction SQL non autorisée : {name}"
                )

    # ------------------------------------------------------
    # Validation des tables et des schémas
    # ------------------------------------------------------

    def _check_tables(self, tree):

        scopes = list(traverse_scope(tree))

        if not scopes:
            raise SQLValidationError(
                "Impossible de vérifier les sources SQL."
            )

        for scope in scopes:

            for _, (_, source) in scope.selected_sources.items():

                if not isinstance(source, exp.Table):
                    continue

                if not isinstance(source.this, exp.Identifier):
                    raise SQLValidationError(
                        "Source SQL non autorisée."
                    )

                table_name = source.name
                schema_name = source.db or "public"

                if source.catalog:
                    raise SQLValidationError(
                        "Accès à un catalogue externe interdit."
                    )

                if schema_name != "public":
                    raise SQLValidationError(
                        "Schéma PostgreSQL non autorisé."
                    )

                if table_name not in ALLOWED_SCHEMA["public"]:
                    raise SQLValidationError(
                        f"Table non autorisée : {table_name}"
                    )

                source.set(
                    "db",
                    exp.to_identifier("public"),
                )

    # ------------------------------------------------------
    # Limitation du nombre de lignes
    # ------------------------------------------------------

    def _apply_limit(self, tree):

        current_limit = tree.args.get("limit")

        if current_limit is not None:

            if not isinstance(current_limit, exp.Limit):
                raise SQLValidationError(
                    "Type de limite non autorisé."
                )

            value = current_limit.expression

            if not isinstance(value, exp.Literal) or not value.is_int:
                raise SQLValidationError(
                    "La limite doit être un entier."
                )

            requested_limit = int(value.this)

            if requested_limit < 0:
                raise SQLValidationError(
                    "La limite doit être positive."
                )

            return tree.limit(
                min(requested_limit, self.max_rows)
            )

        return tree.limit(self.max_rows)
