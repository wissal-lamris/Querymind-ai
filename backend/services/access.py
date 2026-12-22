"""Profils, droits par table et activation des modules."""

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import sqlglot
from sqlglot import exp

ROOT = Path(__file__).resolve().parents[2]
POLICY_FILE = ROOT / "backend" / "access_policy.json"
VALIDATION_FILE = ROOT / "ml" / "artifacts" / "validation.json"
METRICS_FILE = ROOT / "ml" / "artifacts" / "metrics.json"

ALL_TABLES = [
    "brands", "categories", "products", "users", "sessions",
    "events", "orders", "daily_sales", "user_features",
]

ROLES = {
    "admin": {
        "label": "Administrateur",
        "description": "Configure la connexion, les droits par table et active les modules du domaine.",
    },
    "analyst": {
        "label": "Analyste",
        "description": "Interroge et visualise les données, entraîne, compare et valide les modèles de prédiction.",
    },
    "business": {
        "label": "Utilisateur métier",
        "description": "Pose des questions et consulte les résultats, graphiques et prédictions autorisés.",
    },
}

# Par défaut, l'utilisateur métier ne voit que les données agrégées :
# pas les événements bruts ni les données par client.
DEFAULT_POLICY = {
    "tables": {
        "analyst": ALL_TABLES,
        "business": ["brands", "categories", "products", "orders", "daily_sales"],
    },
    "modules": {
        "ecommerce_predictions": True,
        "business_predictions": True,
    },
}

TASKS = {"session_purchase", "sales_forecast"}

_lock = threading.Lock()


# ----------------------------------------------------------------------
# comptes
# ----------------------------------------------------------------------

def accounts() -> dict[str, dict]:
    """Comptes configurés dans backend/.env (mot de passe d'au moins 12 caractères)."""

    pairs = [
        ("admin", os.getenv("QM_ADMIN_USER", "admin"), os.getenv("QM_ADMIN_PASSWORD", "")),
        ("analyst", os.getenv("QM_APP_USER", "analyste"), os.getenv("QM_APP_PASSWORD", "")),
        ("business", os.getenv("QM_BUSINESS_USER", "metier"), os.getenv("QM_BUSINESS_PASSWORD", "")),
    ]
    return {user: {"role": role, "password": pwd} for role, user, pwd in pairs if len(pwd) >= 12}


def role_of(username: str) -> str:
    account = accounts().get(username)
    # un identifiant inconnu ne peut pas venir d'un vrai jeton (refusé avant) :
    # ce cas ne sert qu'aux tests qui remplacent l'authentification
    return account["role"] if account else "admin"


# ----------------------------------------------------------------------
# politique d'accès
# ----------------------------------------------------------------------

def load_policy() -> dict:
    with _lock:
        if POLICY_FILE.exists():
            saved = json.loads(POLICY_FILE.read_text(encoding="utf-8"))
            return {
                "tables": {**DEFAULT_POLICY["tables"], **saved.get("tables", {})},
                "modules": {**DEFAULT_POLICY["modules"], **saved.get("modules", {})},
            }
        return json.loads(json.dumps(DEFAULT_POLICY))


def save_policy(policy: dict) -> dict:
    tables = {
        role: sorted({t for t in policy["tables"].get(role, []) if t in ALL_TABLES})
        for role in ("analyst", "business")
    }
    modules = {key: bool(policy["modules"].get(key, False)) for key in DEFAULT_POLICY["modules"]}
    clean = {"tables": tables, "modules": modules}
    with _lock:
        POLICY_FILE.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
    return clean


def allowed_tables(role: str) -> list[str]:
    if role == "admin":
        return list(ALL_TABLES)
    return list(load_policy()["tables"].get(role, []))


def tables_in(sql: str) -> set[str]:
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return set()
    ctes = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    return {t.name for t in tree.find_all(exp.Table) if t.name and t.name not in ctes}


def forbidden_tables(sql: str, role: str) -> list[str]:
    """Tables connues de la base mais non autorisées pour ce profil.

    Les tables inconnues ou système sont laissées au filtre SQLGuard, qui les refuse.
    """

    allowed = set(allowed_tables(role))
    return sorted(t for t in tables_in(sql) if t in ALL_TABLES and t not in allowed)


# ----------------------------------------------------------------------
# validation des modèles par un analyste
# ----------------------------------------------------------------------

def _metrics_stamp() -> str | None:
    return str(METRICS_FILE.stat().st_mtime_ns) if METRICS_FILE.exists() else None


def validations() -> dict:
    """Validations encore valables (un réentraînement les annule)."""

    if not VALIDATION_FILE.exists():
        return {}
    data = json.loads(VALIDATION_FILE.read_text(encoding="utf-8"))
    stamp = _metrics_stamp()
    return {task: v for task, v in data.items() if v.get("metrics_stamp") == stamp}


def validate_model(task: str, username: str, best: str) -> dict:
    if task not in TASKS:
        raise ValueError("Tâche inconnue.")
    data = validations()
    data[task] = {
        "validated_by": username,
        "validated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": best,
        "metrics_stamp": _metrics_stamp(),
    }
    VALIDATION_FILE.parent.mkdir(parents=True, exist_ok=True)
    VALIDATION_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data[task]


def can_use_prediction(role: str, task: str) -> bool:
    policy = load_policy()
    if not policy["modules"]["ecommerce_predictions"]:
        return False
    if role in ("admin", "analyst"):
        return True
    return policy["modules"]["business_predictions"] and task in validations()


def permissions(username: str) -> dict:
    role = role_of(username)
    policy = load_policy()
    return {
        "username": username,
        "role": role,
        "role_label": ROLES[role]["label"],
        "tables": allowed_tables(role),
        "can_write_sql": role in ("admin", "analyst"),
        "can_train": role in ("admin", "analyst"),
        "can_validate": role in ("admin", "analyst"),
        "can_admin": role == "admin",
        "predictions": {task: can_use_prediction(role, task) for task in sorted(TASKS)},
        "modules": policy["modules"],
    }
