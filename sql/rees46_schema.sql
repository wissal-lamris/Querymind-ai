-- =====================================================================
-- QueryMind AI — Modèle en étoile de la base e-commerce REES46
-- Source : eCommerce behavior data from multi-category store (Kaggle)
-- Une ligne brute = un événement (view, cart, remove_from_cart, purchase)
-- =====================================================================
-- Ce script est idempotent : il supprime puis recrée tout le schéma métier.
-- Les clés primaires, contraintes d'unicité et clés étrangères sont ajoutées APRÈS le
-- chargement (rees46_post_load.sql) : construites en une passe, elles sont beaucoup
-- plus rapides que vérifiées ligne par ligne pendant le COPY.

DROP MATERIALIZED VIEW IF EXISTS user_features CASCADE;
DROP MATERIALIZED VIEW IF EXISTS daily_sales CASCADE;
DROP MATERIALIZED VIEW IF EXISTS orders CASCADE;
DROP TABLE IF EXISTS events CASCADE;
DROP TABLE IF EXISTS sessions CASCADE;
DROP TABLE IF EXISTS products CASCADE;
DROP TABLE IF EXISTS users CASCADE;
DROP TABLE IF EXISTS brands CASCADE;
DROP TABLE IF EXISTS categories CASCADE;
DROP TYPE IF EXISTS event_type_t CASCADE;

CREATE TYPE event_type_t AS ENUM ('view', 'cart', 'remove_from_cart', 'purchase');

-- ---------------------------------------------------------------------
-- Dimensions
-- ---------------------------------------------------------------------
CREATE TABLE categories (
    category_id    BIGINT NOT NULL,
    category_code  TEXT,            -- ex. electronics.smartphone (peut être vide)
    level1         TEXT,            -- ex. electronics
    level2         TEXT,            -- ex. smartphone
    level3         TEXT
);
COMMENT ON TABLE categories IS 'Catégories de produits. category_code est hiérarchique : niveau1.niveau2.niveau3.';
COMMENT ON COLUMN categories.level1 IS 'Grande famille de produits (electronics, appliances, apparel, furniture...).';

CREATE TABLE brands (
    brand_id    INTEGER NOT NULL,
    brand_name  TEXT NOT NULL
);
COMMENT ON TABLE brands IS 'Marques des produits (samsung, apple, xiaomi...).';

CREATE TABLE products (
    product_id   BIGINT NOT NULL,
    category_id  BIGINT,
    brand_id     INTEGER,
    last_price   NUMERIC(12, 2)
);
COMMENT ON TABLE products IS 'Produits du catalogue, avec leur catégorie, leur marque et le dernier prix observé (en dollars US).';

CREATE TABLE users (
    user_id     BIGINT NOT NULL,
    first_seen  TIMESTAMPTZ NOT NULL,
    last_seen   TIMESTAMPTZ NOT NULL
);
COMMENT ON TABLE users IS 'Clients anonymisés (identifiant numérique uniquement), avec leur première et dernière activité.';

CREATE TABLE sessions (
    session_id    BIGINT NOT NULL,
    user_session  TEXT NOT NULL,
    user_id       BIGINT,
    started_at    TIMESTAMPTZ NOT NULL,
    ended_at      TIMESTAMPTZ NOT NULL,
    n_events      INTEGER NOT NULL,
    n_views       INTEGER NOT NULL,
    n_carts       INTEGER NOT NULL,
    n_purchases   INTEGER NOT NULL,
    revenue       NUMERIC(14, 2) NOT NULL,
    has_purchase  BOOLEAN NOT NULL
);
COMMENT ON TABLE sessions IS 'Sessions de navigation. Une session regroupe les actions d''un client jusqu''à une longue pause.';
COMMENT ON COLUMN sessions.revenue IS 'Somme des prix des achats de la session (dollars US).';

-- ---------------------------------------------------------------------
-- Table de faits, partitionnée par mois (une partition par mois de données)
-- Les partitions sont créées par le script d'ingestion selon les mois présents.
-- ---------------------------------------------------------------------
CREATE TABLE events (
    event_time  TIMESTAMPTZ NOT NULL,
    event_type  event_type_t NOT NULL,
    product_id  BIGINT NOT NULL,
    user_id     BIGINT NOT NULL,
    session_id  BIGINT,
    price       NUMERIC(12, 2)
) PARTITION BY RANGE (event_time);
COMMENT ON TABLE events IS 'Événements clients : chaque consultation (view), ajout au panier (cart), retrait du panier (remove_from_cart) ou achat (purchase).';
COMMENT ON COLUMN events.price IS 'Prix du produit au moment de l''événement (dollars US).';
