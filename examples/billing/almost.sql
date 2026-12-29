SELECT p.order_id, SUM(DISTINCT p.cents) AS revenue_cents
FROM payments AS p
JOIN items AS i ON i.order_id = p.order_id
WHERE p.state = 'captured'
GROUP BY p.order_id;
