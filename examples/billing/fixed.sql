SELECT p.order_id, SUM(p.cents) AS revenue_cents
FROM payments AS p
JOIN (SELECT DISTINCT order_id FROM items) AS i
  ON i.order_id = p.order_id
WHERE p.state = 'captured'
GROUP BY p.order_id;
