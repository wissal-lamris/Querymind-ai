"""
QueryMind AI — Ingestion de la base e-commerce REES46 dans PostgreSQL.

Pipeline en 3 étapes :
  1. CSV bruts  -> Parquet partitionné par mois (DuckDB, lecture hors mémoire, dédoublonnage)
  2. Parquet    -> tables du modèle en étoile (DuckDB) exportées en CSV de staging
  3. Staging    -> PostgreSQL (COPY en flux), partitions mensuelles, index, vues matérialisées

Fonctionne de la même façon sur 900 000 lignes (tests) et sur 285 millions de lignes
(démo finale) : seul le temps d'exécution change.

Exemples :
  python ingestion/ingest.py --input "data/raw/*.csv"
  python ingestion/ingest.py --input "data/raw/2019-Oct.csv" --memory-limit 6GB
  python ingestion/ingest.py --skip-parquet          # repart des Parquet déjà produits
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import time
from pathlib import Path

import duckdb
import psycopg
from psycopg.copy import LibpqWriter

ROOT = Path(__file__).resolve().parent.parent
SQL_DIR = ROOT / "sql"

RAW_COLUMNS = {
    "event_time": "VARCHAR",
    "event_type": "VARCHAR",
    "product_id": "BIGINT",
    "category_id": "BIGINT",
    "category_code": "VARCHAR",
    "brand": "VARCHAR",
    "price": "DOUBLE",
    "user_id": "BIGINT",
    "user_session": "VARCHAR",
}

# Ordre de chargement : les dimensions avant les tables qui les référencent
DIMENSION_TABLES = ["categories", "brands", "products", "users", "sessions"]


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sql_path(p: Path | str) -> str:
    """Chemin utilisable dans une requête DuckDB (slashs, apostrophes échappées)."""
    return str(p).replace("\\", "/").replace("'", "''")


# ---------------------------------------------------------------------------
# Étape 1 : CSV -> Parquet
# ---------------------------------------------------------------------------
def csv_to_parquet(con: duckdb.DuckDBPyConnection, input_glob: str, parquet_dir: Path, dedupe: bool) -> None:
    files = sorted(glob.glob(input_glob))
    if not files:
        sys.exit(f"Aucun fichier ne correspond à {input_glob!r}. Téléchargez d'abord les CSV (voir ingestion/download_rees46.sh).")
    log(f"Étape 1/3 — {len(files)} fichier(s) CSV -> Parquet")
    for f in files:
        log(f"  · {f} ({os.path.getsize(f) / 1e9:.2f} Go)")

    columns = "{" + ", ".join(f"'{k}': '{v}'" for k, v in RAW_COLUMNS.items()) + "}"
    distinct = "DISTINCT" if dedupe else ""
    parquet_dir.mkdir(parents=True, exist_ok=True)

    # Un fichier à la fois : les doublons sont recherchés dans chaque fichier (= un mois),
    # ce qui divise la mémoire nécessaire par le nombre de fichiers.
    for idx, f in enumerate(files):
        t0 = time.time()
        con.execute(f"""
            COPY (
                SELECT {distinct}
                    strptime(replace(event_time, ' UTC', ''), '%Y-%m-%d %H:%M:%S') AS event_time,
                    event_type,
                    product_id,
                    category_id,
                    NULLIF(category_code, '')               AS category_code,
                    NULLIF(lower(trim(brand)), '')          AS brand,
                    price,
                    user_id,
                    NULLIF(user_session, '')                AS user_session,
                    strftime(strptime(replace(event_time, ' UTC', ''), '%Y-%m-%d %H:%M:%S'), '%Y-%m') AS month
                FROM read_csv('{sql_path(f)}', header = true, columns = {columns})
                WHERE event_type IN ('view', 'cart', 'remove_from_cart', 'purchase')
                  AND product_id IS NOT NULL
                  AND user_id IS NOT NULL
            )
            TO '{sql_path(parquet_dir)}'
            (FORMAT PARQUET, PARTITION_BY (month), OVERWRITE_OR_IGNORE true,
             FILENAME_PATTERN 'f{idx}_{{i}}', COMPRESSION zstd)
        """)
        log(f"  · {Path(f).name} converti ({time.time() - t0:.0f} s)")

    n = con.execute(f"SELECT COUNT(*) FROM read_parquet('{sql_path(parquet_dir)}/**/*.parquet')").fetchone()[0]
    log(f"  -> {n:,} événements écrits en Parquet".replace(",", " "))


# ---------------------------------------------------------------------------
# Étape 2 : Parquet -> tables du modèle en étoile (CSV de staging)
# ---------------------------------------------------------------------------
def build_star_schema(con: duckdb.DuckDBPyConnection, parquet_dir: Path, staging_dir: Path) -> list[str]:
    log("Étape 2/3 — Construction du modèle en étoile")
    staging_dir.mkdir(parents=True, exist_ok=True)
    create_raw_view(con, parquet_dir)

    def export(name: str, query: str) -> None:
        t0 = time.time()
        con.execute(f"CREATE OR REPLACE TABLE {name} AS {query}")
        con.execute(f"COPY {name} TO '{sql_path(staging_dir / (name + '.csv'))}' (HEADER false, DELIMITER ',')")
        n = con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        log(f"  · {name:<11} {n:>14,} lignes ({time.time() - t0:.1f} s)".replace(",", " "))

    export("categories", """
        SELECT
            category_id,
            max(category_code)                          AS category_code,
            split_part(max(category_code), '.', 1)      AS level1,
            NULLIF(split_part(max(category_code), '.', 2), '') AS level2,
            NULLIF(split_part(max(category_code), '.', 3), '') AS level3
        FROM raw
        WHERE category_id IS NOT NULL
        GROUP BY category_id
    """)

    export("brands", """
        SELECT CAST(row_number() OVER (ORDER BY brand) AS INTEGER) AS brand_id, brand AS brand_name
        FROM (SELECT DISTINCT brand FROM raw WHERE brand IS NOT NULL)
    """)

    export("products", """
        WITH last AS (
            SELECT
                product_id,
                arg_max(category_id, event_time) AS category_id,
                arg_max(brand, event_time)       AS brand,
                arg_max(price, event_time)       AS last_price
            FROM raw
            GROUP BY product_id
        )
        SELECT l.product_id, l.category_id, b.brand_id, round(l.last_price, 2) AS last_price
        FROM last l
        LEFT JOIN brands b ON b.brand_name = l.brand
    """)

    export("users", """
        SELECT user_id, min(event_time) AS first_seen, max(event_time) AS last_seen
        FROM raw
        GROUP BY user_id
    """)

    export("sessions", """
        SELECT
            CAST(row_number() OVER (ORDER BY min(event_time), user_session) AS BIGINT) AS session_id,
            user_session,
            arg_min(user_id, event_time)                                   AS user_id,
            min(event_time)                                                AS started_at,
            max(event_time)                                                AS ended_at,
            CAST(count(*) AS INTEGER)                                      AS n_events,
            CAST(count(*) FILTER (WHERE event_type = 'view') AS INTEGER)     AS n_views,
            CAST(count(*) FILTER (WHERE event_type = 'cart') AS INTEGER)     AS n_carts,
            CAST(count(*) FILTER (WHERE event_type = 'purchase') AS INTEGER) AS n_purchases,
            round(coalesce(sum(price) FILTER (WHERE event_type = 'purchase'), 0), 2) AS revenue,
            count(*) FILTER (WHERE event_type = 'purchase') > 0            AS has_purchase
        FROM raw
        WHERE user_session IS NOT NULL
        GROUP BY user_session
    """)

    return export_events(con, staging_dir)


def create_raw_view(con: duckdb.DuckDBPyConnection, parquet_dir: Path) -> None:
    source = f"read_parquet('{sql_path(parquet_dir)}/**/*.parquet', hive_partitioning = true)"
    columns = {column[0] for column in con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()}
    # Les Parquet de la release sont à plat et n'ont pas de colonne month.
    month = "" if "month" in columns else ", strftime(event_time, '%Y-%m') AS month"
    con.execute(f"CREATE OR REPLACE VIEW raw AS SELECT *{month} FROM {source}")


def export_events(con: duckdb.DuckDBPyConnection, staging_dir: Path) -> list[str]:
    # La table de faits est exportée mois par mois : un fichier par partition PostgreSQL.
    months = [r[0] for r in con.execute("SELECT DISTINCT month FROM raw ORDER BY month").fetchall()]
    for month in months:
        t0 = time.time()
        out = staging_dir / f"events_{month.replace('-', '_')}.csv"
        con.execute(f"""
            COPY (
                SELECT r.event_time, r.event_type, r.product_id, r.user_id, s.session_id, round(r.price, 2)
                FROM raw r
                LEFT JOIN sessions s ON s.user_session = r.user_session
                WHERE r.month = '{month}'
            ) TO '{sql_path(out)}' (HEADER false, DELIMITER ',')
        """)
        log(f"  · events {month}  exporté ({out.stat().st_size / 1e9:.2f} Go, {time.time() - t0:.1f} s)")
    return months


# ---------------------------------------------------------------------------
# Étape 3 : chargement PostgreSQL
# ---------------------------------------------------------------------------
def copy_file(cur: psycopg.Cursor, table: str, path: Path, columns: str | None = None) -> None:
    """COPY en flux. LibpqWriter envoie chaque bloc directement au serveur : la mémoire reste
    constante (~1 Mo) même si PostgreSQL écrit plus lentement que le fichier n'est lu."""
    cols = f" ({columns})" if columns else ""
    with cur.copy(f"COPY {table}{cols} FROM STDIN (FORMAT csv)", writer=LibpqWriter(cur)) as copy, \
            open(path, "rb") as fh:
        while chunk := fh.read(1024 * 1024):
            copy.write(chunk)


# Réglages appliqués pendant la création des index et des tables de synthèse :
# peu de mémoire par opération et pas de processus parallèles, pour qu'un PC
# de 16 Go (avec Windows et Docker) ne manque jamais de mémoire.
LOW_MEMORY_SETTINGS = [
    "SET maintenance_work_mem = '256MB'",
    "SET work_mem = '64MB'",
    "SET max_parallel_maintenance_workers = 0",
    "SET max_parallel_workers_per_gather = 0",
]


def post_load_steps() -> list[tuple[str, str]]:
    """Découpe rees46_post_load.sql en étapes nommées (lignes « -- @step »)."""
    steps, name, lines = [], None, []
    for line in (SQL_DIR / "rees46_post_load.sql").read_text(encoding="utf-8").splitlines():
        if line.startswith("-- @step "):
            if name:
                steps.append((name, "\n".join(lines)))
            name, lines = line[len("-- @step "):].strip(), []
        elif name:
            lines.append(line)
    if name:
        steps.append((name, "\n".join(lines)))
    return steps


def run_post_load(cur: psycopg.Cursor, reader_user: str) -> None:
    for setting in LOW_MEMORY_SETTINGS:
        cur.execute(setting)
    cur.execute("SELECT set_config('qm.reader_user', %s, false)", (reader_user,))
    steps = post_load_steps()
    for i, (name, sql) in enumerate(steps, 1):
        t0 = time.time()
        log(f"  · [{i}/{len(steps)}] {name} ...")
        cur.execute(sql)  # autocommit : chaque étape est validée dès qu'elle se termine
        log(f"    terminé ({time.time() - t0:.0f} s)")


def load_postgres(dsn: str, staging_dir: Path, months: list[str], reader_user: str) -> None:
    log("Étape 3/3 — Chargement dans PostgreSQL")
    with psycopg.connect(dsn, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SET TIME ZONE 'UTC'")
        cur.execute((SQL_DIR / "rees46_schema.sql").read_text(encoding="utf-8"))
        log("  · schéma créé")

        for table in DIMENSION_TABLES:
            t0 = time.time()
            copy_file(cur, table, staging_dir / f"{table}.csv")
            log(f"  · {table:<11} chargée ({time.time() - t0:.1f} s)")

        for month in months:
            year, mon = map(int, month.split("-"))
            nxt = f"{year + (mon == 12)}-{(mon % 12) + 1:02d}"
            part = f"events_{year}_{mon:02d}"
            cur.execute(
                f"CREATE TABLE {part} PARTITION OF events "
                f"FOR VALUES FROM ('{month}-01 00:00:00+00') TO ('{nxt}-01 00:00:00+00')"
            )
            t0 = time.time()
            copy_file(cur, part, staging_dir / f"{part}.csv",
                      "event_time, event_type, product_id, user_id, session_id, price")
            log(f"  · {part} chargée ({time.time() - t0:.1f} s)")

        run_post_load(cur, reader_user)

        cur.execute("SELECT COUNT(*) FROM events")
        log(f"Terminé : {cur.fetchone()[0]:,} événements dans PostgreSQL".replace(",", " "))


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingestion REES46 -> PostgreSQL (modèle en étoile)")
    parser.add_argument("--input", default=str(ROOT / "data/raw/*.csv"), help="motif des CSV bruts")
    parser.add_argument("--parquet-dir", default=str(ROOT / "data/parquet/events"))
    parser.add_argument("--staging-dir", default=str(ROOT / "data/staging"))
    parser.add_argument("--pg-dsn", default=os.getenv("INGEST_PG_DSN", "postgresql://qm_admin:qm_admin_pwd@localhost:5432/rees46"))
    parser.add_argument("--reader-user", default=os.getenv("READER_USER", "qm_reader"))
    parser.add_argument("--memory-limit", default="4GB", help="mémoire max de DuckDB (ex. 4GB, 8GB)")
    parser.add_argument("--threads", type=int, default=min(os.cpu_count() or 4, 4),
                        help="nombre de threads DuckDB (moins de threads = moins de mémoire)")
    parser.add_argument("--no-dedupe", action="store_true", help="ne pas supprimer les doublons exacts (plus rapide)")
    parser.add_argument("--skip-parquet", action="store_true", help="réutiliser les Parquet existants")
    parser.add_argument("--skip-load", action="store_true", help="s'arrêter avant PostgreSQL")
    parser.add_argument("--load-only", action="store_true", help="charger dans PostgreSQL les fichiers de staging déjà produits")
    parser.add_argument("--post-load-only", action="store_true",
                        help="ne refaire que la dernière étape (clés, index, tables de synthèse) ; reprend où elle s'est arrêtée")
    args = parser.parse_args()

    parquet_dir, staging_dir = Path(args.parquet_dir), Path(args.staging_dir)
    started = time.time()

    if args.post_load_only:
        log("Dernière étape — clés, index et tables de synthèse")
        with psycopg.connect(args.pg_dsn, autocommit=True) as conn, conn.cursor() as cur:
            run_post_load(cur, args.reader_user)
        log(f"Durée totale : {(time.time() - started) / 60:.1f} min")
        return

    if args.load_only:
        months = sorted(p.stem[len("events_"):].replace("_", "-") for p in staging_dir.glob("events_*.csv"))
        if not months:
            sys.exit("Aucun fichier events_*.csv dans le dossier de staging : lancez d'abord l'ingestion sans --load-only.")
        load_postgres(args.pg_dsn, staging_dir, months, args.reader_user)
        log(f"Durée totale : {(time.time() - started) / 60:.1f} min")
        return

    con = duckdb.connect(str(staging_dir.parent / "ingest.duckdb"))
    con.execute(f"SET memory_limit = '{args.memory_limit}'")
    con.execute(f"SET threads = {args.threads}")
    con.execute(f"SET temp_directory = '{sql_path(staging_dir.parent / 'duckdb_tmp')}'")
    con.execute("SET preserve_insertion_order = false")  # permet le traitement hors mémoire

    if not args.skip_parquet:
        csv_to_parquet(con, args.input, parquet_dir, dedupe=not args.no_dedupe)
    months = build_star_schema(con, parquet_dir, staging_dir)
    con.close()

    if not args.skip_load:
        load_postgres(args.pg_dsn, staging_dir, months, args.reader_user)
    log(f"Durée totale : {(time.time() - started) / 60:.1f} min")


if __name__ == "__main__":
    main()
