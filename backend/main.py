import os
from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from pathlib import Path
from typing import Annotated

import jwt
import psycopg
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg.rows import dict_row
from pydantic import BaseModel, Field


from dataclasses import asdict

from backend.services.sql_guard import SQLGuard

from backend.services.query_runner import (
    QueryRunner,
    QueryRejectedError,
    QueryExecutionError,
)

from backend.schemas.query import (
    QueryRequest,
    QueryValidationResponse,
    QueryExecutionResponse,
)

from threading import Lock

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from backend.schemas.text_to_sql import (
    AskRequest,
    AskResponse,
    AssistantStatus,
)
from backend.services.ollama_client import (
    OllamaClient,
    OllamaClientError,
)
from backend.services.text_to_sql import TextToSQLService


load_dotenv(Path(__file__).with_name(".env"))
app = FastAPI(title="QueryMind AI")
bearer = HTTPBearer(auto_error=False)
issuer = "querymind"
schema_query = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8-sig")


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


def auth_settings() -> tuple[str, str, str]:
    username = os.getenv("QM_APP_USER", "analyste")
    password = os.getenv("QM_APP_PASSWORD", "")
    secret = os.getenv("QM_JWT_SECRET", "")
    if len(password) < 12 or len(secret.encode()) < 32:
        raise HTTPException(503, "Configurez le compte et le secret de session du backend.")
    return username, password, secret


def authenticated_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    invalid = HTTPException(
        401, "Connectez-vous pour continuer.", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is None:
        raise invalid
    username, _, secret = auth_settings()
    try:
        payload = jwt.decode(
            credentials.credentials, secret, algorithms=["HS256"], issuer=issuer,
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.InvalidTokenError:
        raise invalid from None
    if payload["sub"] != username:
        raise invalid
    return username


@app.post("/api/auth/login")
def login(body: Login, response: Response):
    username, password, secret = auth_settings()
    password_matches = compare_digest(body.password.encode(), password.encode())
    if body.username != username or not password_matches:
        raise HTTPException(401, "Identifiant ou mot de passe incorrect.")
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": username, "iss": issuer, "iat": now, "exp": now + timedelta(minutes=30)},
        secret, algorithm="HS256",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer"}


@app.get("/api/schema")
def inspect_schema(
    response: Response, _: Annotated[str, Depends(authenticated_user)],
):
    dsn = os.getenv("QM_READER_DSN")
    if not dsn:
        raise HTTPException(503, "Configurez la connexion PostgreSQL en lecture seule.")
    try:
        with psycopg.connect(dsn, connect_timeout=5, row_factory=dict_row) as connection:
            connection.read_only = True
            connection.execute("SET LOCAL statement_timeout = '5s'")
            tables = connection.execute(schema_query).fetchall()
    except psycopg.Error:
        raise HTTPException(503, "Le schéma PostgreSQL est temporairement inaccessible.") from None
    response.headers["Cache-Control"] = "no-store"
    return {"tables": tables}


# ==========================================
# VALIDATION DES REQUETES SQL
# ==========================================

@app.post(
    "/api/queries/validate",
    response_model=QueryValidationResponse,
)
def validate_query(
    body: QueryRequest,
    response: Response,
    _: Annotated[str, Depends(authenticated_user)],
):

    response.headers["Cache-Control"] = "no-store"

    try:
        guard = SQLGuard(
            max_rows=int(
                os.getenv("QM_SQL_MAX_ROWS", "1000")
            )
        )

        result = guard.validate(body.sql)

        return QueryValidationResponse(
            valid=result.valid,
            sql=result.sql,
            error=result.error,
        )

    except ValueError:
        raise HTTPException(
            status_code=503,
            detail="Configuration SQL invalide.",
        ) from None



# ==========================================
# EXECUTION SECURISEE DES REQUETES SQL
# ==========================================

@app.post(
    "/api/queries/execute",
    response_model=QueryExecutionResponse,
)
def execute_query(
    body: QueryRequest,
    response: Response,
    _: Annotated[str, Depends(authenticated_user)],
):

    response.headers["Cache-Control"] = "no-store"

    runner = None

    try:
        runner = QueryRunner()

        result = runner.execute(body.sql)

        return QueryExecutionResponse(
            **asdict(result)
        )

    except QueryRejectedError as exc:

        raise HTTPException(
            status_code=400,
            detail={
                "code": "SQL_REJECTED",
                "message": str(exc),
            },
        ) from None

    except QueryExecutionError:

        raise HTTPException(
            status_code=503,
            detail={
                "code": "SQL_EXECUTION_ERROR",
                "message": "Exécution SQL impossible.",
            },
        ) from None

    except ValueError:

        raise HTTPException(
            status_code=503,
            detail="Configuration SQL invalide.",
        ) from None

    finally:
        if runner is not None:
            runner.close()


# ==========================================
# ASSISTANT TEXT-TO-SQL
# ==========================================

_assistant: TextToSQLService | None = None
_assistant_lock = Lock()


def get_assistant() -> TextToSQLService:
    """Crée le service une seule fois (lecture du schéma au premier appel)."""

    global _assistant

    with _assistant_lock:

        if _assistant is None:

            dsn = os.getenv("QM_READER_DSN")

            if not dsn:
                raise HTTPException(
                    503, "Configurez la connexion PostgreSQL en lecture seule."
                )

            try:
                url = make_url(dsn).set(drivername="postgresql+psycopg")

                engine = create_engine(
                    url,
                    poolclass=NullPool,
                    connect_args={"connect_timeout": 5},
                )

                _assistant = TextToSQLService.from_engine(
                    OllamaClient(),
                    QueryRunner(),
                    engine,
                )

                engine.dispose()

            except Exception:
                raise HTTPException(
                    503, "Assistant indisponible : base de données inaccessible."
                ) from None

        return _assistant


@app.post(
    "/api/assistant/warm-up",
    response_model=AssistantStatus,
)
def warm_up_assistant(
    response: Response,
    _: Annotated[str, Depends(authenticated_user)],
    assistant: Annotated[TextToSQLService, Depends(get_assistant)],
):
    """Charge le modèle et lui fait lire le schéma (à appeler après la connexion)."""

    response.headers["Cache-Control"] = "no-store"

    try:
        assistant.warm_up()

    except OllamaClientError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "LLM_UNAVAILABLE",
                "message": str(exc),
            },
        ) from None

    return AssistantStatus(
        ready=True,
        model=assistant.ollama.model,
    )


@app.post(
    "/api/queries/ask",
    response_model=AskResponse,
)
def ask_question(
    body: AskRequest,
    response: Response,
    _: Annotated[str, Depends(authenticated_user)],
    assistant: Annotated[TextToSQLService, Depends(get_assistant)],
):
    """Question en langage naturel -> SQL -> résultat."""

    response.headers["Cache-Control"] = "no-store"

    answer = assistant.ask(body.question)

    if answer.status == "llm_unavailable":
        raise HTTPException(
            status_code=503,
            detail={
                "code": "LLM_UNAVAILABLE",
                "message": answer.error or "Le modèle est indisponible.",
            },
        )

    data = AskResponse(
        question=answer.question,
        status=answer.status,
        sql=answer.sql,
        error=answer.error,
        attempts=answer.attempts,
    )

    if answer.result is not None:
        data.columns = answer.result.columns
        data.rows = answer.result.rows
        data.row_count = answer.result.row_count
        data.execution_time_ms = answer.result.execution_time_ms

    return data
