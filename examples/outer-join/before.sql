SELECT a.id, COUNT(t.account_id) AS open_tickets
FROM accounts AS a
LEFT JOIN tickets AS t
  ON t.account_id = a.id AND t.status = 'open'
GROUP BY a.id;
