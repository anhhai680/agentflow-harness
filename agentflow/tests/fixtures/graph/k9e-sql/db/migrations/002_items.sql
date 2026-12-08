CREATE TABLE [dbo].[order_items] (
    id INT PRIMARY KEY,
    order_id INT NOT NULL,
    product_id INT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id)
);

ALTER TABLE order_items ADD CONSTRAINT fk_p FOREIGN KEY (product_id) REFERENCES products (id);

CREATE TABLE products (
    id INT PRIMARY KEY,
    price DECIMAL(10, 2) DEFAULT 0
);
