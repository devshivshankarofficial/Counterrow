SELECT p.order_id, SUM(p.cents) AS revenue_cents
FROM payments AS p
WHERE p.state = 'captured'
  AND EXISTS (
    SELECT 1 FROM items AS i
    WHERE i.order_id = p.order_id
  )
GROUP BY p.order_id;
