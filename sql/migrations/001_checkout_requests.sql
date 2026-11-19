CREATE TABLE checkout_requests (
    idempotency_key UUID PRIMARY KEY,
    request_payload JSONB NOT NULL,
    order_id INTEGER UNIQUE REFERENCES orders(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);