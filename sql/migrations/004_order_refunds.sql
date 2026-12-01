CREATE TABLE order_refunds (
    order_id INTEGER PRIMARY KEY REFERENCES orders(id),
    request_key UUID NOT NULL UNIQUE,
    stripe_refund_id TEXT UNIQUE,
    payment_intent_id TEXT NOT NULL,
    amount_cents BIGINT NOT NULL CHECK (amount_cents > 0),
    status TEXT NOT NULL DEFAULT 'requested'
        CHECK (status IN ('requested', 'pending', 'requires_action', 'succeeded', 'failed', 'canceled')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
