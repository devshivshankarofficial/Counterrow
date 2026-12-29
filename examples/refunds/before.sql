SELECT id FROM sales AS s
WHERE NOT EXISTS (
  SELECT 1 FROM refunds AS r WHERE r.sale_id = s.id
);
