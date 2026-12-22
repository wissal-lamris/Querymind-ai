"""Outils communs aux scripts d'analyse et d'entraînement."""

import os
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "ml" / "artifacts"
FIGURES = ROOT / "docs" / "figures"

load_dotenv(ROOT / "backend" / ".env")


def connect():
    """Connexion en lecture seule (compte qm_reader)."""

    dsn = os.getenv("QM_READER_DSN")

    if not dsn:
        raise SystemExit("QM_READER_DSN manquant dans backend/.env")

    conn = psycopg.connect(dsn, autocommit=True)

    # Les requêtes d'analyse peuvent dépasser le délai par défaut (30 s).
    conn.execute("SET statement_timeout = '600s'")

    return conn


def query(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        columns = [c.name for c in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=columns)
