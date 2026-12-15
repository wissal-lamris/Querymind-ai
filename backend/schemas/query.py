
from typing import Any

from pydantic import BaseModel, Field, ConfigDict


# ==========================================
# REQUETE SQL ENTRANTE
# ==========================================

class QueryRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    sql: str = Field(
        min_length=1,
        max_length=20000,
        description="Requête SQL à valider ou exécuter",
    )


# ==========================================
# RESULTAT DE VALIDATION
# ==========================================

class QueryValidationResponse(BaseModel):

    valid: bool
    sql: str | None = None
    error: str | None = None


# ==========================================
# RESULTAT D'EXECUTION
# ==========================================

class QueryExecutionResponse(BaseModel):

    sql: str
    columns: list[str]
    column_types: list[str]
    rows: list[list[Any]]

    row_count: int = Field(ge=0)

    execution_time_ms: float = Field(ge=0)


# ==========================================
# ERREUR STRUCTUREE
# ==========================================

class QueryErrorResponse(BaseModel):

    code: str
    message: str
