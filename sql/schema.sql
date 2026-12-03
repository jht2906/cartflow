CREATE TABLE products (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL,
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0)
);

CREATE TABLE orders (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'placed',
    paid_at TIMESTAMPTZ,
    stripe_session_id TEXT UNIQUE,
    stripe_checkout_url TEXT,
    total_cents BIGINT NOT NULL CHECK (total_cents >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE order_items (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    UNIQUE (order_id, product_id)
);

CREATE TABLE checkout_requests (
    idempotency_key UUID PRIMARY KEY,
    request_payload JSONB NOT NULL,
    order_id INTEGER UNIQUE REFERENCES orders(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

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

CREATE TABLE refund_requests (
    order_id INTEGER PRIMARY KEY REFERENCES orders(id),
    reason TEXT NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 500),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TIMESTAMPTZ
);

CREATE TABLE merchant_payouts (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_key UUID NOT NULL UNIQUE,
    amount_cents BIGINT NOT NULL CHECK (amount_cents > 0),
    status TEXT NOT NULL DEFAULT 'reserved' CHECK (status IN ('reserved', 'settled', 'failed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_at TIMESTAMPTZ
);

CREATE TABLE merchant_journal (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN (
        'payment', 'fee', 'refund', 'refund_reversal',
        'payout_reserved', 'payout_settled', 'payout_released'
    )),
    debit_account TEXT NOT NULL CHECK (debit_account IN ('clearing', 'available', 'reserved', 'fees')),
    credit_account TEXT NOT NULL CHECK (credit_account IN ('clearing', 'available', 'reserved', 'fees')),
    amount_cents BIGINT NOT NULL CHECK (amount_cents > 0),
    order_id INTEGER REFERENCES orders(id),
    payout_id INTEGER REFERENCES merchant_payouts(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (debit_account <> credit_account),
    CHECK ((order_id IS NULL) <> (payout_id IS NULL))
);

CREATE TABLE customers (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE customer_sessions (
    token_hash BYTEA PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    expires_at TIMESTAMPTZ NOT NULL
);

ALTER TABLE orders ADD COLUMN customer_id INTEGER REFERENCES customers(id);
CREATE INDEX orders_customer_id_order_id_idx ON orders (customer_id, id DESC);
CREATE INDEX customer_sessions_customer_id_idx ON customer_sessions (customer_id);

ALTER TABLE orders
    ADD COLUMN checkout_checked_at TIMESTAMPTZ,
    ADD COLUMN checkout_review_reason TEXT;

ALTER TABLE orders ADD COLUMN delivery_address JSONB;

CREATE TABLE order_shipments (
    order_id INTEGER PRIMARY KEY REFERENCES orders(id),
    carrier TEXT NOT NULL CHECK (char_length(carrier) BETWEEN 1 AND 80),
    tracking_number TEXT NOT NULL CHECK (char_length(tracking_number) BETWEEN 1 AND 120),
    shipped_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
