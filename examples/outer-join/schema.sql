CREATE TABLE accounts (id INTEGER PRIMARY KEY);
CREATE TABLE tickets (
    account_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    FOREIGN KEY (account_id) REFERENCES accounts(id)
);
