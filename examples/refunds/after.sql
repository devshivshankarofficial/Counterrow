SELECT id FROM sales
WHERE id NOT IN (SELECT sale_id FROM refunds);
