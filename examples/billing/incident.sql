INSERT INTO orders VALUES (4001), (4002), (4003), (4004);
INSERT INTO payments VALUES
  (1, 4001, 'pending', 1499),
  (2, 4002, 'captured', 7900),
  (3, 4003, 'captured', 3800),
  (4, 4004, 'captured', 1500);
INSERT INTO items VALUES
  (1, 4001), (2, 4001), (3, 4002), (4, 4003),
  (5, 4003), (6, 4003), (7, 4004);
