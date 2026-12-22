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
from pydantic import BaseModel, ConfigDict, Field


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
from backend.services.access import (
    ALL_TABLES,
    ROLES,
    accounts,
    can_use_prediction,
    forbidden_tables,
    load_policy,
    permissions,
    save_policy,
    validate_model,
    validations,
)
from backend.schemas.text_to_sql import SessionPredictionRequest
from backend.services.prediction import (
    PredictionService,
    PredictionUnavailable,
)


load_dotenv(Path(__file__).with_name(".env"))
app = FastAPI(title="QueryMind AI")
bearer = HTTPBearer(auto_error=False)
issuer = "querymind"
schema_query = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8-sig")


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


def auth_settings() -> tuple[dict, str]:
    users = accounts()
    secret = os.getenv("QM_JWT_SECRET", "")
    if not users or len(secret.encode()) < 32:
        raise HTTPException(503, "Configurez les comptes et le secret de session du backend.")
    return users, secret


def authenticated_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    invalid = HTTPException(
        401, "Connectez-vous pour continuer.", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is None:
        raise invalid
    users, secret = auth_settings()
    try:
        payload = jwt.decode(
            credentials.credentials, secret, algorithms=["HS256"], issuer=issuer,
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.InvalidTokenError:
        raise invalid from None
    if payload["sub"] not in users or payload.get("role") != users[payload["sub"]]["role"]:
        raise invalid
    return payload["sub"]


def current_permissions(
    username: Annotated[str, Depends(authenticated_user)],
) -> dict:
    return permissions(username)


def forbid(message: str):
    raise HTTPException(403, message)


@app.post("/api/auth/login")
def login(body: Login, response: Response):
    users, secret = auth_settings()
    account = users.get(body.username)
    expected = account["password"] if account else "x" * 32
    password_matches = compare_digest(body.password.encode(), expected.encode())
    if account is None or not password_matches:
        raise HTTPException(401, "Identifiant ou mot de passe incorrect.")
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": body.username, "role": account["role"], "iss": issuer,
         "iat": now, "exp": now + timedelta(minutes=30)},
        secret, algorithm="HS256",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer", "role": account["role"]}


@app.get("/api/me")
def me(response: Response, perms: Annotated[dict, Depends(current_permissions)]):
    """Profil connecté et droits associés."""

    response.headers["Cache-Control"] = "no-store"
    return perms


@app.get("/api/schema")
def inspect_schema(
    response: Response, perms: Annotated[dict, Depends(current_permissions)],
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
    allowed = set(perms["tables"])
    return {"tables": [t for t in tables if t["name"] in allowed]}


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
    perms: Annotated[dict, Depends(current_permissions)],
):

    response.headers["Cache-Control"] = "no-store"

    if not perms["can_write_sql"]:
        forbid("Votre profil ne permet pas d'écrire du SQL : posez votre question en langage naturel.")
    blocked = forbidden_tables(body.sql, perms["role"])
    if blocked:
        forbid("Tables non autorisées pour votre profil : " + ", ".join(blocked) + ".")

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
    perms: Annotated[dict, Depends(current_permissions)],
):

    response.headers["Cache-Control"] = "no-store"

    if not perms["can_write_sql"]:
        forbid("Votre profil ne permet pas d'écrire du SQL : posez votre question en langage naturel.")
    blocked = forbidden_tables(body.sql, perms["role"])
    if blocked:
        forbid("Tables non autorisées pour votre profil : " + ", ".join(blocked) + ".")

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
# PREDICTIONS (MODULES B ET C)
# ==========================================

_predictor = PredictionService()


def get_predictor() -> PredictionService:
    return _predictor


def _predict(call):
    try:
        return call()
    except PredictionUnavailable as exc:
        raise HTTPException(503, str(exc)) from None


@app.get("/api/predictions/models")
def prediction_models(
    response: Response,
    perms: Annotated[dict, Depends(current_permissions)],
    predictor: Annotated[PredictionService, Depends(get_predictor)],
):
    """Comparaison des modèles entraînés, avec leur statut de validation."""

    response.headers["Cache-Control"] = "no-store"
    metrics = _predict(predictor.metrics)
    visible = {task: info for task, info in metrics.items() if perms["predictions"].get(task)}
    if not visible:
        forbid("Aucune prédiction n'est encore disponible pour votre profil.")
    done = validations()
    for task, info in visible.items():
        info["validation"] = done.get(task)
    return visible


@app.post("/api/predictions/session")
def predict_session(
    body: SessionPredictionRequest,
    response: Response,
    perms: Annotated[dict, Depends(current_permissions)],
    predictor: Annotated[PredictionService, Depends(get_predictor)],
):
    """Probabilité qu'une session se termine par un achat."""

    response.headers["Cache-Control"] = "no-store"
    if not perms["predictions"].get("session_purchase"):
        forbid("Cette prédiction n'est pas encore validée par un analyste ou n'est pas activée.")
    return _predict(lambda: predictor.session_probability(**body.model_dump()))


@app.get("/api/predictions/forecast")
def predict_forecast(
    response: Response,
    perms: Annotated[dict, Depends(current_permissions)],
    predictor: Annotated[PredictionService, Depends(get_predictor)],
    family: str | None = None,
    days: int = 7,
):
    """Prévision du chiffre d'affaires journalier (total ou par famille)."""

    response.headers["Cache-Control"] = "no-store"
    if not perms["predictions"].get("sales_forecast"):
        forbid("Cette prédiction n'est pas encore validée par un analyste ou n'est pas activée.")
    if not 1 <= days <= 30:
        raise HTTPException(422, "days doit être compris entre 1 et 30.")
    return _predict(lambda: predictor.forecast(family, days))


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
    perms: Annotated[dict, Depends(current_permissions)],
    assistant: Annotated[TextToSQLService, Depends(get_assistant)],
    predictor: Annotated[PredictionService, Depends(get_predictor)],
):
    """Question en langage naturel -> SQL -> résultat, ou prédiction."""

    response.headers["Cache-Control"] = "no-store"

    # Module B : une question prédictive part vers les modèles,
    # les autres vers le Text-to-SQL.
    task = predictor.detect(body.question)
    if task is not None:
        key = "session_purchase" if task == "classification" else "sales_forecast"
        if not perms["predictions"].get(key):
            return AskResponse(
                question=body.question,
                status="forbidden",
                error="Cette prédiction n'est pas encore validée par un analyste, ou elle n'est pas activée pour votre profil.",
            )

    try:
        prediction = predictor.answer(body.question)
    except PredictionUnavailable as exc:
        raise HTTPException(503, str(exc)) from None

    if prediction is not None:
        return AskResponse(
            question=body.question,
            status="prediction",
            prediction=prediction,
        )

    answer = assistant.ask(body.question)

    if answer.status == "success":
        blocked = forbidden_tables(answer.sql or "", perms["role"])
        if blocked:
            return AskResponse(
                question=body.question,
                status="forbidden",
                sql=answer.sql,
                error="Cette question utilise des données non autorisées pour votre profil : " + ", ".join(blocked) + ".",
            )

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


# ==========================================
# VALIDATION ET ENTRAINEMENT DES MODELES (ANALYSTE)
# ==========================================

class ValidationRequest(BaseModel):
    task: str = Field(pattern="^(session_purchase|sales_forecast)$")


@app.post("/api/predictions/validate")
def validate_prediction(
    body: ValidationRequest,
    response: Response,
    perms: Annotated[dict, Depends(current_permissions)],
    predictor: Annotated[PredictionService, Depends(get_predictor)],
):
    """L'analyste valide un modèle : il devient visible pour les utilisateurs métier."""

    response.headers["Cache-Control"] = "no-store"
    if not perms["can_validate"]:
        forbid("Seuls l'analyste et l'administrateur peuvent valider un modèle.")
    best = _predict(predictor.metrics)[body.task]["best"]
    return validate_model(body.task, perms["username"], best)


_training = {"state": "idle", "started_at": None, "finished_at": None, "log": ""}
_training_lock = Lock()


def _run_training(predictor: PredictionService):
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "ml" / "train.py")],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    with _training_lock:
        _training["state"] = "done" if result.returncode == 0 else "error"
        _training["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _training["log"] = (result.stdout + result.stderr)[-4000:]
    # recharger les nouveaux modèles
    predictor.__init__(predictor.artifacts)


@app.post("/api/predictions/train")
def train_models(
    response: Response,
    perms: Annotated[dict, Depends(current_permissions)],
    predictor: Annotated[PredictionService, Depends(get_predictor)],
):
    """Réentraîne et compare les 8 modèles en arrière-plan (environ 1 à 2 minutes)."""

    response.headers["Cache-Control"] = "no-store"
    if not perms["can_train"]:
        forbid("Seuls l'analyste et l'administrateur peuvent entraîner les modèles.")
    with _training_lock:
        if _training["state"] == "running":
            return _training
        _training.update(state="running", started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                         finished_at=None, log="")
    import threading
    threading.Thread(target=_run_training, args=(predictor,), daemon=True).start()
    return _training


@app.get("/api/predictions/train")
def training_status(
    response: Response,
    perms: Annotated[dict, Depends(current_permissions)],
):
    response.headers["Cache-Control"] = "no-store"
    if not perms["can_train"]:
        forbid("Seuls l'analyste et l'administrateur peuvent entraîner les modèles.")
    return _training


# ==========================================
# ADMINISTRATION
# ==========================================

class PolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tables: dict[str, list[str]]
    modules: dict[str, bool]


@app.get("/api/admin/overview")
def admin_overview(
    response: Response,
    perms: Annotated[dict, Depends(current_permissions)],
):
    """Connexion à la base, comptes, droits par table et modules."""

    response.headers["Cache-Control"] = "no-store"
    if not perms["can_admin"]:
        forbid("Réservé à l'administrateur.")
    dsn = os.getenv("QM_READER_DSN", "")
    url = make_url(dsn) if dsn else None
    connection = {"host": url.host if url else None, "port": url.port if url else None,
                  "database": url.database if url else None, "user": url.username if url else None,
                  "status": "non configurée", "read_only": None}
    if dsn:
        try:
            with psycopg.connect(dsn, connect_timeout=5) as conn:
                row = conn.execute("SHOW default_transaction_read_only").fetchone()
                connection["read_only"] = row[0] == "on"
                connection["status"] = "connectée"
        except psycopg.Error:
            connection["status"] = "inaccessible"
    users = [{"username": name, "role": acc["role"], "role_label": ROLES[acc["role"]]["label"],
              "description": ROLES[acc["role"]]["description"]} for name, acc in accounts().items()]
    return {"connection": connection, "users": users, "roles": ROLES,
            "tables": ALL_TABLES, "policy": load_policy()}


@app.put("/api/admin/policy")
def admin_update_policy(
    body: PolicyUpdate,
    response: Response,
    perms: Annotated[dict, Depends(current_permissions)],
):
    response.headers["Cache-Control"] = "no-store"
    if not perms["can_admin"]:
        forbid("Réservé à l'administrateur.")
    return save_policy(body.model_dump())
