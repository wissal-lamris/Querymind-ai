FEW_SHOT_EXAMPLES = [
    {
        "question": "Combien de catégories y a-t-il ?",
        "sql": """
SELECT COUNT(*) AS total_categories
FROM categories;
""".strip(),
    },
    {
        "question": "Quelles sont les 5 familles de produits qui comptent le plus de produits ?",
        "sql": """
SELECT c.level1, COUNT(*) AS total_products
FROM products p
JOIN categories c ON c.category_id = p.category_id
WHERE c.level1 IS NOT NULL
GROUP BY c.level1
ORDER BY total_products DESC
LIMIT 5;
""".strip(),
    },
    {
        "question": "Quel est le chiffre d'affaires par mois ?",
        "sql": """
SELECT DATE_TRUNC('month', sale_date) AS month,
       SUM(revenue) AS total_revenue
FROM daily_sales
GROUP BY month
ORDER BY month;
""".strip(),
    },
    {
        "question": "Quelles sont les 5 marques qui génèrent le plus de chiffre d'affaires ?",
        "sql": """
SELECT b.brand_name, SUM(d.revenue) AS total_revenue
FROM daily_sales d
JOIN brands b ON b.brand_id = d.brand_id
GROUP BY b.brand_name
ORDER BY total_revenue DESC
LIMIT 5;
""".strip(),
    },
    {
        "question": "Chiffre d'affaires par famille de produits en novembre 2019.",
        "sql": """
SELECT c.level1, SUM(d.revenue) AS total_revenue
FROM daily_sales d
JOIN categories c ON c.category_id = d.category_id
WHERE d.sale_date >= '2019-11-01'
  AND d.sale_date < '2019-12-01'
  AND c.level1 IS NOT NULL
GROUP BY c.level1
ORDER BY total_revenue DESC;
""".strip(),
    },
    {
        "question": "Quel est le taux de conversion des vues en achats par jour ?",
        "sql": """
SELECT sale_date,
       ROUND(100.0 * SUM(n_purchases) / NULLIF(SUM(n_views), 0), 2) AS conversion_rate
FROM daily_sales
GROUP BY sale_date
ORDER BY sale_date;
""".strip(),
    },
    {
        "question": "Combien de clients n'ont jamais acheté ?",
        "sql": """
SELECT COUNT(*) AS customers_without_purchase
FROM user_features
WHERE frequency = 0;
""".strip(),
    },
    {
        "question": "Quel est le panier moyen ?",
        "sql": """
SELECT ROUND(AVG(order_amount), 2) AS average_order_amount
FROM orders;
""".strip(),
    },
    {
        "question": "Qui sont les 10 clients qui ont le plus dépensé ?",
        "sql": """
SELECT user_id, monetary, frequency
FROM user_features
ORDER BY monetary DESC
LIMIT 10;
""".strip(),
    },
    {
        "question": "Nombre d'événements par type le 1er octobre 2019.",
        "sql": """
SELECT event_type, COUNT(*) AS total_events
FROM events
WHERE event_time >= '2019-10-01'
  AND event_time < '2019-10-02'
GROUP BY event_type;
""".strip(),
    },
    {
        "question": "Combien de visites se terminent par un achat ?",
        "sql": """
SELECT COUNT(*) AS sessions_with_purchase
FROM sessions
WHERE has_purchase;
""".strip(),
    },
    {
        "question": "Efface la table des clients.",
        "sql": "UNANSWERABLE",
    },
    {
        "question": "Qui a gagné le match hier ?",
        "sql": "UNANSWERABLE",
    },
]


def build_examples_context() -> str:
    """Construit les exemples destinés au LLM."""

    lines = []

    for index, example in enumerate(
        FEW_SHOT_EXAMPLES, start=1
    ):
        lines.append(
            f"Example {index}:\n"
            f"Question: {example['question']}\n"
            f"SQL: {example['sql']}"
        )

    return "\n\n".join(lines)
