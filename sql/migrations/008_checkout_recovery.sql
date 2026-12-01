ALTER TABLE orders
    ADD COLUMN checkout_checked_at TIMESTAMPTZ,
    ADD COLUMN checkout_review_reason TEXT;
