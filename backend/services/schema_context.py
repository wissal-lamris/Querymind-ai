
from sqlalchemy import inspect


class SchemaContext:
    """Construit le contexte SQL destiné au moteur Text-to-SQL."""

    ALLOWED_RELATIONS = {
        "brands",
        "categories",
        "products",
        "users",
        "sessions",
        "events",
        "orders",
        "daily_sales",
        "user_features",
    }

    def __init__(self, engine, schema="public"):
        self.engine = engine
        self.schema = schema

    def get_schema(self):
        """Récupère les métadonnées PostgreSQL."""

        inspector = inspect(self.engine)

        tables = inspector.get_table_names(
            schema=self.schema
        )

        views = inspector.get_view_names(
            schema=self.schema
        )

        materialized_views = inspector.get_materialized_view_names(
            schema=self.schema
        )

        relations = {}

        for name in sorted(set(tables + views + materialized_views)):

            if name not in self.ALLOWED_RELATIONS:
                continue

            columns = inspector.get_columns(
                name,
                schema=self.schema
            )

            if name in tables:
                primary_key = inspector.get_pk_constraint(
                    name,
                    schema=self.schema
                ).get("constrained_columns", [])

                foreign_keys = inspector.get_foreign_keys(
                    name,
                    schema=self.schema
                )
                relation_type = "table"

            else:
                primary_key = []
                foreign_keys = []

                relation_type = (
                    "materialized_view"
                    if name in materialized_views
                    else "view"
                )

            relations[name] = {
                "type": relation_type,
                "columns": [
                    {
                        "name": column["name"],
                        "type": str(column["type"]),
                        "nullable": column.get("nullable", True),
                    }
                    for column in columns
                ],
                "primary_key": primary_key,
                "foreign_keys": foreign_keys,
            }

        return relations

    def build_context(self):
        """Transforme les métadonnées en contexte pour le LLM."""

        relations = self.get_schema()

        lines = [
            "Database: PostgreSQL",
            f"Schema: {self.schema}",
            "Available relations:",
        ]

        for name, metadata in relations.items():

            lines.append(
                f"\n{metadata['type'].upper()}: "
                f"{self.schema}.{name}"
            )

            for column in metadata["columns"]:

                nullable = (
                    "NULL"
                    if column["nullable"]
                    else "NOT NULL"
                )

                lines.append(
                    f"  - {column['name']} "
                    f"{column['type']} {nullable}"
                )

            if metadata["primary_key"]:

                keys = ", ".join(metadata["primary_key"])

                lines.append(
                    f"  PRIMARY KEY: {keys}"
                )

            for fk in metadata["foreign_keys"]:

                source = ", ".join(
                    fk["constrained_columns"]
                )

                target = ", ".join(
                    fk["referred_columns"]
                )

                target_table = fk["referred_table"]

                target_schema = (
                    fk.get("referred_schema")
                    or self.schema
                )

                if (
                    target_schema != self.schema
                    or target_table not in self.ALLOWED_RELATIONS
                ):
                    continue

                lines.append(
                    f"  FOREIGN KEY: ({source}) -> "
                    f"{target_schema}.{target_table}({target})"
                )

        return "\n".join(lines)
