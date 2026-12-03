ALTER TABLE orders ADD COLUMN delivery_address JSONB;

CREATE TABLE order_shipments (
    order_id INTEGER PRIMARY KEY REFERENCES orders(id),
    carrier TEXT NOT NULL CHECK (char_length(carrier) BETWEEN 1 AND 80),
    tracking_number TEXT NOT NULL CHECK (char_length(tracking_number) BETWEEN 1 AND 120),
    shipped_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
