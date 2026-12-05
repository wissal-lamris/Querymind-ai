-- =====================================================================
-- Exécuté après le chargement : clés, index, tables de synthèse, statistiques.
--
-- Le fichier est découpé en étapes (lignes « -- @step ») exécutées une par une
-- par ingest.py. Chaque étape est validée dès qu'elle se termine et peut être
-- relancée sans erreur : si le traitement s'arrête, il reprend à l'étape suivante
-- (python ingestion/ingest.py --post-load-only).
-- =====================================================================

-- @step Clés primaires des dimensions
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'categories_pkey') THEN
    ALTER TABLE categories ADD CONSTRAINT categories_pkey PRIMARY KEY (category_id);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'brands_pkey') THEN
    ALTER TABLE brands ADD CONSTRAINT brands_pkey PRIMARY KEY (brand_id);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'brands_brand_name_key') THEN
    ALTER TABLE brands ADD CONSTRAINT brands_brand_name_key UNIQUE (brand_name);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_pkey') THEN
    ALTER TABLE products ADD CONSTRAINT products_pkey PRIMARY KEY (product_id);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'users_pkey') THEN
    ALTER TABLE users ADD CONSTRAINT users_pkey PRIMARY KEY (user_id);
  END IF;
END $$;

-- @step Clé primaire des sessions
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sessions_pkey') THEN
    ALTER TABLE sessions ADD CONSTRAINT sessions_pkey PRIMARY KEY (session_id);
  END IF;
END $$;

-- @step Unicité des identifiants de session
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sessions_user_session_key') THEN
    ALTER TABLE sessions ADD CONSTRAINT sessions_user_session_key UNIQUE (user_session);
  END IF;
END $$;

-- @step Clés étrangères (liens entre les tables)
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_category_fk') THEN
    ALTER TABLE products ADD CONSTRAINT products_category_fk FOREIGN KEY (category_id) REFERENCES categories (category_id);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_brand_fk') THEN
    ALTER TABLE products ADD CONSTRAINT products_brand_fk FOREIGN KEY (brand_id) REFERENCES brands (brand_id);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sessions_user_fk') THEN
    ALTER TABLE sessions ADD CONSTRAINT sessions_user_fk FOREIGN KEY (user_id) REFERENCES users (user_id);
  END IF;
END $$;

-- @step Index des dimensions
CREATE INDEX IF NOT EXISTS idx_products_category ON products (category_id);
CREATE INDEX IF NOT EXISTS idx_products_brand    ON products (brand_id);
CREATE INDEX IF NOT EXISTS idx_sessions_user     ON sessions (user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_started  ON sessions (started_at);

-- @step Index des événements : date
CREATE INDEX IF NOT EXISTS idx_events_time ON events (event_time);

-- @step Index des événements : type
CREATE INDEX IF NOT EXISTS idx_events_type ON events (event_type);

-- @step Index des événements : client
CREATE INDEX IF NOT EXISTS idx_events_user ON events (user_id);

-- @step Index des événements : produit
CREATE INDEX IF NOT EXISTS idx_events_product ON events (product_id);

-- @step Index des événements : session
CREATE INDEX IF NOT EXISTS idx_events_session ON events (session_id);

-- @step Statistiques des tables chargées (pour que PostgreSQL choisisse les bons plans)
ANALYZE categories, brands, products, users, sessions, events;

-- @step Table de synthèse orders (commandes)
CREATE MATERIALIZED VIEW IF NOT EXISTS orders AS
SELECT
    e.session_id                     AS order_id,
    e.user_id,
    MIN(e.event_time)                AS ordered_at,
    COUNT(*)                         AS n_items,
    SUM(e.price)                     AS order_amount
FROM events e
WHERE e.event_type = 'purchase'
GROUP BY e.session_id, e.user_id;
CREATE UNIQUE INDEX IF NOT EXISTS orders_order_user_idx ON orders (order_id, user_id);
CREATE INDEX IF NOT EXISTS orders_ordered_at_idx ON orders (ordered_at);
COMMENT ON MATERIALIZED VIEW orders IS 'Commandes : achats d''une même session regroupés (montant en dollars US).';

-- @step Table de synthèse daily_sales (ventes par jour, catégorie, marque)
CREATE MATERIALIZED VIEW IF NOT EXISTS daily_sales AS
SELECT
    (e.event_time AT TIME ZONE 'UTC')::date                     AS sale_date,
    p.category_id,
    p.brand_id,
    COUNT(*) FILTER (WHERE e.event_type = 'view')                AS n_views,
    COUNT(*) FILTER (WHERE e.event_type = 'cart')                AS n_carts,
    COUNT(*) FILTER (WHERE e.event_type = 'purchase')            AS n_purchases,
    COALESCE(SUM(e.price) FILTER (WHERE e.event_type = 'purchase'), 0) AS revenue
FROM events e
JOIN products p ON p.product_id = e.product_id
GROUP BY 1, 2, 3;
CREATE INDEX IF NOT EXISTS daily_sales_date_idx ON daily_sales (sale_date);
CREATE INDEX IF NOT EXISTS daily_sales_category_idx ON daily_sales (category_id);
COMMENT ON MATERIALIZED VIEW daily_sales IS 'Vues, ajouts au panier, achats et chiffre d''affaires par jour, catégorie et marque.';

-- @step Table de synthèse user_features (variables RFM par client)
CREATE MATERIALIZED VIEW IF NOT EXISTS user_features AS
WITH ref AS (SELECT MAX(event_time) AS max_time FROM events),
per_user AS (                       -- un seul passage sur les 23 millions de sessions
    SELECT
        user_id,
        COUNT(*)                                   AS n_sessions,
        SUM(n_views)                               AS n_views,
        SUM(n_carts)                               AS n_carts,
        SUM(n_purchases)                           AS frequency,
        SUM(revenue)                               AS monetary,
        MAX(ended_at) FILTER (WHERE has_purchase)  AS last_purchase
    FROM sessions
    GROUP BY user_id
)
SELECT
    u.user_id,
    COALESCE(p.n_sessions, 0)                                          AS n_sessions,
    COALESCE(p.n_views, 0)                                             AS n_views,
    COALESCE(p.n_carts, 0)                                             AS n_carts,
    COALESCE(p.frequency, 0)                                           AS frequency,
    COALESCE(p.monetary, 0)                                            AS monetary,
    EXTRACT(EPOCH FROM (ref.max_time - p.last_purchase)) / 86400.0     AS recency_days,
    EXTRACT(EPOCH FROM (ref.max_time - u.first_seen)) / 86400.0        AS tenure_days
FROM users u
CROSS JOIN ref
LEFT JOIN per_user p ON p.user_id = u.user_id;
CREATE UNIQUE INDEX IF NOT EXISTS user_features_user_idx ON user_features (user_id);
COMMENT ON MATERIALIZED VIEW user_features IS 'Variables par client : sessions, vues, paniers, nombre d''achats (fréquence), dépense totale (montant), jours depuis le dernier achat (récence).';

-- @step Droits du compte en lecture seule
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_setting('qm.reader_user', true)) THEN
    EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I', current_setting('qm.reader_user'));
  END IF;
END
$$;

-- @step Statistiques pour l'optimiseur
ANALYZE;
