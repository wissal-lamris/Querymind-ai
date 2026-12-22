from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ==========================================
# QUESTION EN LANGAGE NATUREL
# ==========================================

class AskRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    question: str = Field(
        min_length=1,
        max_length=500,
        description="Question en français ou en anglais",
    )


# ==========================================
# TENTATIVE DE GENERATION
# ==========================================

class AskAttempt(BaseModel):

    sql: str
    error: str | None = None


# ==========================================
# REPONSE DE L'ASSISTANT
# ==========================================

class AskResponse(BaseModel):

    question: str

    # success | unanswerable | error | prediction
    status: str

    sql: str | None = None
    columns: list[str] = []
    rows: list[list[Any]] = []
    row_count: int = Field(default=0, ge=0)
    execution_time_ms: float = Field(default=0, ge=0)

    error: str | None = None
    attempts: list[AskAttempt] = []

    # rempli quand la question est prédictive (modules B et C)
    prediction: dict[str, Any] | None = None


class AssistantStatus(BaseModel):

    ready: bool
    model: str


# ==========================================
# PREDICTIONS (MODULES B ET C)
# ==========================================

class SessionPredictionRequest(BaseModel):

    model_config = ConfigDict(extra="forbid")

    n_views: int = Field(ge=1, le=10000)
    n_carts: int = Field(ge=0, le=1000)
    start_hour: int = Field(ge=0, le=23)
    start_dow: int = Field(ge=0, le=6, description="0 = lundi, 6 = dimanche")
