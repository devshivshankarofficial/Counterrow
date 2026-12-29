CREATE TABLE accounts (id INTEGER PRIMARY KEY);
CREATE TABLE tickets (
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    status TEXT NOT NULL CHECK (status IN ('open', 'closed'))
);
