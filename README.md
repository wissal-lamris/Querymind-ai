# QueryMind AI — Intelligent SQL Analytics & Predictive BI Platform

Projet de fin d'année (PFA) — EMSI, 5e année Intelligence Artificielle et Data Science.

**Équipe :** Wissal Lamris, Aya Laik, Malak Chabli

Plateforme web de Business Intelligence augmentée par l'IA : interrogation d'une base PostgreSQL en langage naturel (Text-to-SQL), prédiction guidée par la question (régression et classification, 4 modèles comparés), prédiction dans le domaine e-commerce et visualisation (Plotly, Matplotlib).

## Jeu de données

**eCommerce behavior data from multi category store** (REES46)

- Source Kaggle : https://www.kaggle.com/datasets/mkechinov/ecommerce-behavior-data-from-multi-category-store
- Fichiers d'origine : `2019-Oct.csv` et `2019-Nov.csv` (14,7 Go)
- Volume : 109 950 743 événements (104,3 M vues, 4,0 M ajouts au panier, 1,7 M achats), 5,3 millions de clients, 23 millions de sessions

Chaque ligne correspond à une action d'un visiteur sur un produit : date, type d'action, produit, catégorie, marque, prix, client anonymisé et session.

**Données nettoyées du projet :** les deux fichiers Parquet produits par l'ETL (1,85 Go) sont dans la Release **data-v1** de ce dépôt (onglet « Releases »).

## Reconstruire la base PostgreSQL

1. Cloner le dépôt : `git clone https://github.com/wissal-lamris/querymind-ai.git` puis `cd querymind-ai`
2. Télécharger les deux fichiers Parquet de la Release **data-v1** dans le dossier `data/parquet/events/`
3. Lancer PostgreSQL : `docker compose up -d`
4. Créer l'environnement Python :
   `python -m venv .venv`, puis `.\.venv\Scripts\Activate.ps1`, puis `pip install -r ingestion/requirements.txt`
5. Construire et charger la base (environ 30 à 45 min) :
   `python ingestion/ingest.py --skip-parquet --memory-limit 2GB --threads 2`

Pour repartir des CSV d'origine (Kaggle) placés dans `data/raw/` :
`python ingestion/ingest.py --input "data/raw/*.csv" --memory-limit 2GB --threads 2 --no-dedupe`

## Modèle de données (PostgreSQL)

Modèle en étoile : `events` (table de faits partitionnée par mois), `sessions`, `users`, `products`, `brands`, `categories`, et trois tables de synthèse : `orders`, `daily_sales`, `user_features` (variables RFM).

| Table | Lignes |
| --- | --- |
| events | 109 950 743 |
| sessions | 23 016 650 |
| users | 5 316 649 |
| products | 206 876 |
| brands | 4 303 |
| categories | 691 |

## Technologies

PostgreSQL 16 (Docker Compose) · Python · DuckDB · Polars · PyArrow · psycopg · FastAPI · React · Plotly · Matplotlib · Scikit-learn · XGBoost · LightGBM

## Structure

    docker-compose.yml        PostgreSQL 16
    infra/postgres/init/      création des bases et du compte en lecture seule
    ingestion/ingest.py       pipeline ETL (CSV -> Parquet -> modèle en étoile -> PostgreSQL)
    sql/                      schéma en étoile, clés, index et tables de synthèse

## Avancement

- [x] Semaine 1 : infrastructure Docker, ETL et chargement des 110 millions d'événements
- [ ] Analyse exploratoire, backend FastAPI, frontend React
- [ ] Text-to-SQL, visualisation, prédiction