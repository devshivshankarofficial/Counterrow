CREATE TABLE orders (
    id INTEGER PRIMARY KEY
);

CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id)
);

CREATE TABLE payments (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    state TEXT NOT NULL CHECK (state IN ('captured', 'pending')),
    cents INTEGER NOT NULL CHECK (cents > 0)
);
