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

INSERT INTO merchant_journal (kind, debit_account, credit_account, amount_cents, order_id, created_at)
SELECT 'payment', 'clearing', 'available', total_cents, id, COALESCE(paid_at, created_at)
FROM orders WHERE status = 'paid' AND total_cents > 0
ORDER BY id;

INSERT INTO merchant_journal (kind, debit_account, credit_account, amount_cents, order_id, created_at)
SELECT 'fee', 'available', 'fees', fee_cents, id, paid_date
FROM (
    SELECT id, floor((total_cents::NUMERIC * 3 + 50) / 100)::BIGINT AS fee_cents,
           COALESCE(paid_at, created_at) AS paid_date
    FROM orders WHERE status = 'paid'
) AS charges
WHERE fee_cents > 0
ORDER BY id;

INSERT INTO merchant_journal (kind, debit_account, credit_account, amount_cents, order_id, created_at)
SELECT 'refund', 'available', 'clearing', amount_cents, order_id, updated_at
FROM order_refunds WHERE status = 'succeeded'
ORDER BY order_id;
