# cartflow
An e-commerce app with reliable order processing and a sales analytics pipeline.

## Payment lifecycle

The backend can reserve inventory for a pending order, record a confirmed
payment, or release the reservation after confirmed expiry. The storefront
uses `POST /checkout` to start Stripe Checkout. Existing order history is
available through `GET /orders/{order_id}`. Stripe orders require the original
checkout key in the `Order-Access-Key` header. The storefront saves it in the
checkout tab, so customers can refresh their receipt and reopen their latest
order from that tab.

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
CVC. The application reports payment after it verifies the
result with Stripe. Checkout uses SGD and card payments in Stripe's test environment.

If session creation fails, retry the same cart in the same browser tab so
Cartflow can reuse the order and Stripe idempotency key. Orders without a
recorded Stripe session stop accepting session creation retries after one
hour.

### Recover missed webhooks

From the repository root, run this with the API's own database and Stripe
sandbox configuration:

```powershell
.\.venv\Scripts\python.exe reconcile_checkout.py
```

The command checks pending orders against Stripe. It records completed
payments and restores inventory for confirmed expired sessions. Open sessions
and completed sessions with payment still pending retain their reservations.
It is safe to rerun the command or run it while webhooks are enabled.

If the session creation response was lost, the command looks for a matching
session in Stripe after the one-hour retry window. An order with no match or
multiple matches is reported for review and keeps its reservation. Check
Stripe before releasing stock for those orders.

## Portfolio demo

Start the API, storefront, and Stripe webhook listener using the setup above.
Use fresh sandbox orders for each scenario.

1. **Successful payment.** Add an item, note the stock and sales totals, and
   complete Stripe Checkout with the test card. On return, check for
   **Payment confirmed** on the order page. Go back to the storefront and
   open **Merchant > Sales** and verify the new sale appears
   once and the stock is down by the purchased quantity.
2. **Expired checkout.** Start another checkout and leave it unpaid. Find the
   pending order's `stripe_session_id` in PostgreSQL and expire that session
   with the authenticated Stripe CLI using
   `stripe post /v1/checkout/sessions/cs_test_.../expire`. Verify the listener
   shows an HTTP 200 and that Cartflow restores stock without adding a sale.
3. **Missed webhook recovery.** Stop the local listener, start a new checkout,
   and expire it in Stripe as above. Verify the order is still pending in
   Cartflow, then run `reconcile_checkout.py` and check that the order becomes
   expired and stock returns. Run it again to show the stock is only
   restored once. Restart the listener afterward.

## Merchant orders

Open `/merchant` from **Merchant** on the storefront. The protected **Sales** view shows totals, top products, and daily sales. Set a random
`MERCHANT_ACCESS_KEY` of at least 32 characters in the backend's ignored
`.env` and restart the API. To generate a key, run
`python -c "import secrets; print(secrets.token_urlsafe(32))"` locally.
Enter that value in the dashboard. The page holds it in memory until you
lock the dashboard, navigate away, or reload.

Filter orders by status and select an order number to see the items,
payment time, and Stripe Checkout Session reference. Pending orders older
than an hour are flagged for attention. Use **Refresh orders** after
completing a sandbox purchase to see it move from pending to paid.
