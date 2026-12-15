DATABASE_GUIDE = """
Business context: REES46 e-commerce store (multi-category),
user behaviour from 2019-10-01 to 2019-11-30.
All timestamps are in UTC. All prices and amounts are in US dollars.

Meaning of each relation:

- brands: one row per brand. Use brand_name to display a brand.
- categories: one row per category. level1 = product family
  (electronics, appliances, apparel...), level2 = sub-family,
  level3 = detail, category_code = level1.level2.level3.
  These columns can be NULL.
- products: one row per product. last_price = last known price.
  brand_id and category_id can be NULL (products without brand
  or without category).
- users: one row per customer (5.3 million), including customers
  who never bought anything.
- sessions: one row per visit. n_views, n_carts, n_purchases,
  revenue (amount purchased during the visit),
  has_purchase (TRUE if at least one purchase in the visit).
- events: raw events, about 110 million rows. VERY LARGE:
  always filter on an event_time range when using it.
  event_type values: 'view', 'cart', 'purchase'.
- orders: one row per order (purchases of one session).
  Columns: order_id, user_id, ordered_at, n_items, order_amount.
  orders has NO has_purchase column: every row is a purchase.
- daily_sales: one row per day, category and brand.
  n_views, n_carts, n_purchases, revenue (purchases only).
  Best relation for totals and trends over time.
- user_features: one row per customer (all customers).
  frequency = number of purchases (0 = never bought),
  monetary = total amount spent, recency_days = days since the
  last purchase (NULL if never bought), n_sessions = visits.

Vocabulary:

- "achats" / "purchases" = purchase events = SUM(n_purchases).
- "commandes" / "orders" = rows of orders.
- "chiffre d'affaires" / "revenue" = SUM(revenue) of daily_sales.
- "clients" / "customers" = users (or user_features).
- "panier moyen" = AVG(order_amount) of orders.

Rules:

- Prefer daily_sales, orders, sessions or user_features over events
  for totals: they are much faster.
- To show a brand or a category, JOIN brands or categories and
  return the name (brand_name, level1...), not only the id.
- When ranking brands or categories, exclude NULL ids.
- Use only the columns listed in the schema for each relation.
""".strip()
