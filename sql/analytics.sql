SELECT
    COUNT(*) AS order_count,
    COALESCE(SUM(total_cents), 0) AS total_sales_cents
FROM orders
WHERE status = 'placed';

SELECT
    COALESCE(SUM(oi.quantity), 0) AS units_sold
FROM order_items AS oi
JOIN orders AS o ON o.id = oi.order_id
WHERE o.status = 'placed';

SELECT
    p.id AS product_id,
    p.name,
    SUM(oi.quantity) AS units_sold,
    SUM(
        oi.quantity::BIGINT * oi.unit_price_cents
    ) AS sales_cents
FROM order_items AS oi
JOIN orders AS o ON o.id = oi.order_id
JOIN products AS p ON p.id = oi.product_id
WHERE o.status = 'placed'
GROUP BY p.id, p.name
ORDER BY units_sold DESC, p.id
LIMIT 5;


WITH days AS (
    SELECT
        (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Singapore')::DATE
        - offset_days AS sale_date
    FROM generate_series(0, 6) AS offsets(offset_days)
),
daily_sales AS (
    SELECT
        (created_at AT TIME ZONE 'Asia/Singapore')::DATE AS sale_date,
        COUNT(*) AS order_count,
        SUM(total_cents) AS sales_cents
    FROM orders
    WHERE status = 'placed'
      AND created_at >= (
          (
              (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Singapore')::DATE
              - 6
          )::TIMESTAMP AT TIME ZONE 'Asia/Singapore'
      )
      AND created_at < (
          (
              (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Singapore')::DATE
              + 1
          )::TIMESTAMP AT TIME ZONE 'Asia/Singapore'
      )
    GROUP BY 1
)
SELECT
    d.sale_date,
    COALESCE(s.order_count, 0) AS order_count,
    COALESCE(s.sales_cents, 0) AS sales_cents
FROM days AS d
LEFT JOIN daily_sales AS s ON s.sale_date = d.sale_date
ORDER BY d.sale_date;