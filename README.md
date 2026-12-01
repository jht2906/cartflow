# cartflow
An e-commerce app with reliable order processing and a sales analytics pipeline.

## Payment lifecycle

The backend can reserve inventory for a pending order, record a confirmed
payment, or release the reservation after confirmed expiry. The storefront
uses Stripe Checkout for new payments. The original order placement endpoint
is still available for legacy callers.

Pending and expired orders are excluded from sales. Paid orders appear
on the day payment was recorded in Singapore time. Existing placed orders
continue to be reported on their order date.

For a fresh PostgreSQL database, apply `sql/schema.sql`. For an existing
database that already has migration 001, apply
`sql/migrations/002_order_payment_state.sql` before running the API.
Apply the same schema or migration to the dedicated `cartflow_test` database
before running `python -m pytest`.

## Stripe test checkout

Apply `sql/migrations/003_stripe_checkout.sql` after migration 002 on
existing databases, including the test database. Fresh databases use
`sql/schema.sql`.

Set these values in your local, ignored `.env` file:

```dotenv
STRIPE_SECRET_KEY=sk_test_...
STRIPE_WEBHOOK_SECRET=whsec_...
CHECKOUT_RETURN_ORIGIN=http://localhost:5173
```

Start the API with `python -m uvicorn main:app --port 8000` and run
`npm run dev` in `frontend` to start the storefront. With the Stripe CLI
authenticated to your test account, forward both events:

```sh
stripe listen --events checkout.session.completed,checkout.session.expired --forward-to localhost:8000/webhooks/stripe
```

Use the signing secret printed by that command and restart the API after
changing it. Add a product to the cart, choose Checkout, and use Stripe's
test card `4242 4242 4242 4242` with a future expiry and any three-digit
CVC. The application reports payment only after it receives the verified
webhook. Checkout uses SGD and card payments in Stripe's test environment.

If session creation fails, retry the same cart in the same browser tab so
Cartflow can reuse the order and Stripe idempotency key. Orders without a
recorded Stripe session stop accepting session creation retries after one
hour. Reservations with no matching Stripe expiry event currently need
manual reconciliation.
