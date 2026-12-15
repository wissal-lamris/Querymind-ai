import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

from backend.prompts.text_to_sql_prompt import PromptBuilder
from backend.services.ollama_client import (
    OllamaClient,
    OllamaClientError,
)
from backend.services.query_runner import (
    QueryExecutionError,
    QueryResult,
    QueryRunner,
)
from backend.services.schema_context import SchemaContext


UNANSWERABLE = "UNANSWERABLE"


# ==========================================================
# 1. RESULTAT
# ==========================================================

@dataclass
class TextToSQLResult:
    question: str
    status: str  # success | unanswerable | error | llm_unavailable
    sql: str | None = None
    result: QueryResult | None = None
    error: str | None = None
    attempts: list[dict] = field(default_factory=list)


# ==========================================================
# 2. NETTOYAGE DE LA REPONSE DU MODELE
# ==========================================================

def clean_sql(text: str) -> str:
    """Extrait la requête SQL de la réponse du modèle."""

    text = (text or "").strip()

    # Bloc ```sql ... ``` n'importe où dans la réponse
    block = re.search(
        r"```(?:sql)?\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL
    )

    if block:
        text = block.group(1).strip()

    text = re.sub(r"^```(?:sql)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    text = re.sub(r"^SQL\s*:\s*", "", text, flags=re.IGNORECASE)

    # Texte d'introduction avant la requête ("Here is the query: ...")
    start = re.search(r"\b(SELECT|WITH)\b", text, flags=re.IGNORECASE)

    if start and start.start() > 0:
        text = text[start.start():]

    return text.strip().rstrip(";").strip()


def is_unanswerable(text: str) -> bool:
    return text.strip().strip(".!").upper() == UNANSWERABLE


# ==========================================================
# 3. SERVICE TEXT-TO-SQL
# ==========================================================

class TextToSQLService:
    """Question en langage naturel -> SQL -> résultat."""

    def __init__(
        self,
        ollama: OllamaClient,
        runner: QueryRunner,
        schema: dict,
        schema_context: str,
        max_attempts: int = 2,
    ):
        if max_attempts < 1:
            raise ValueError("max_attempts doit être au moins 1.")

        self.ollama = ollama
        self.runner = runner
        self.schema = schema
        self.schema_context = schema_context
        self.max_attempts = max_attempts

    @classmethod
    def from_engine(cls, ollama, runner, engine, max_attempts=2):
        """Construit le service à partir de la vraie base."""

        context = SchemaContext(engine)

        return cls(
            ollama=ollama,
            runner=runner,
            schema=context.get_schema(),
            schema_context=context.build_context(),
            max_attempts=max_attempts,
        )

    # ------------------------------------------------------
    # Préchargement
    # ------------------------------------------------------

    def warm_up(self) -> None:
        """Charge le modèle et lui fait lire une première fois le schéma.

        Ollama garde en mémoire le début du prompt (schéma, guide,
        exemples) : les questions suivantes sont alors beaucoup
        plus rapides.
        """

        self.ollama.warm_up()

        self.ollama.generate(
            PromptBuilder.build_prompt(
                "Combien de catégories y a-t-il ?",
                self.schema_context,
            ),
            system=PromptBuilder.get_system_prompt(),
        )

    # ------------------------------------------------------
    # Question -> résultat
    # ------------------------------------------------------

    def ask(self, question: str) -> TextToSQLResult:

        prompt = PromptBuilder.build_prompt(
            question, self.schema_context
        )

        system = PromptBuilder.get_system_prompt()

        attempts = []

        for _ in range(self.max_attempts):

            try:
                answer = self.ollama.generate(prompt, system=system)
            except OllamaClientError as exc:
                return TextToSQLResult(
                    question=question,
                    status="llm_unavailable",
                    error=str(exc),
                    attempts=attempts,
                )

            sql = clean_sql(answer)

            if is_unanswerable(sql):
                attempts.append({"sql": UNANSWERABLE, "error": None})

                return TextToSQLResult(
                    question=question,
                    status="unanswerable",
                    error="Question hors du périmètre de la base ou interdite.",
                    attempts=attempts,
                )

            try:
                result = self.runner.execute(sql)

            except QueryExecutionError as exc:
                attempts.append({"sql": sql, "error": str(exc)})

                # Nouvelle tentative : on montre l'erreur au modèle.
                prompt = PromptBuilder.build_correction_prompt(
                    question,
                    self.schema_context,
                    sql,
                    self.explain_error(sql, str(exc)),
                )
                continue

            # On garde le SQL lisible du modèle ;
            # result.sql contient la version sécurisée exécutée.
            attempts.append({"sql": sql, "error": None})

            return TextToSQLResult(
                question=question,
                status="success",
                sql=sql,
                result=result,
                attempts=attempts,
            )

        return TextToSQLResult(
            question=question,
            status="error",
            sql=attempts[-1]["sql"] if attempts else None,
            error=attempts[-1]["error"] if attempts else None,
            attempts=attempts,
        )

    # ------------------------------------------------------
    # Explication de l'erreur pour le modèle
    # ------------------------------------------------------

    def explain_error(self, sql: str, error: str) -> str:
        """Ajoute au message d'erreur les colonnes réellement disponibles."""

        lines = [error]

        if "Temps maximal" in error:
            lines.append(
                "The query was too slow. Use daily_sales, orders, "
                "sessions or user_features instead of events, or "
                "filter events on a short event_time range."
            )

        try:
            tree = sqlglot.parse_one(sql, read="postgres")
            tables = {table.name for table in tree.find_all(exp.Table)}
        except sqlglot.errors.ParseError:
            tables = set()

        for table in sorted(tables):

            if table in self.schema:
                columns = ", ".join(
                    column["name"]
                    for column in self.schema[table]["columns"]
                )
                lines.append(f"Columns of {table}: {columns}")

            else:
                lines.append(
                    f"Relation {table} does not exist. Available relations: "
                    + ", ".join(sorted(self.schema))
                )

        return "\n".join(lines)
