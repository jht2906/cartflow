ALTER TABLE orders
    ADD COLUMN stripe_session_id TEXT UNIQUE,
    ADD COLUMN stripe_checkout_url TEXT;
