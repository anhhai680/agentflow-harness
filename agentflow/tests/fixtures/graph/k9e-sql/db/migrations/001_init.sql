-- the shop's first tables
CREATE TABLE customers (
    id INT PRIMARY KEY,
    name VARCHAR(80) NOT NULL DEFAULT 'anonymous' -- a display name
);

/* orders belong to a customer */
CREATE TABLE IF NOT EXISTS "orders" (
    id INT PRIMARY KEY,
    customer_id INT REFERENCES customers(id),
    note TEXT DEFAULT 'it''s fine; really'
);
