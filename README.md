# CartFlow

CartFlow is a full-stack storefront with Stripe Checkout in test mode. It reserves inventory during checkout, confirms payment on the server, and gives merchants a dashboard for orders and sales.

![CartFlow storefront with a keyboard in the cart and Stripe test checkout instructions](docs/screenshots/storefront.png)

**Stack** · React and TypeScript · FastAPI · PostgreSQL · Stripe Checkout · pytest

**Companion project.** [Payment Reconciliation](https://github.com/jht2906/payment-reconciliation) compares CartFlow-style payment and refund exports with synthetic provider records to flag missing transactions, duplicates, and amount mismatches.

## Checkout walkthrough

1. **Shop and check out.** The cart shows availability and a server-priced purchase becomes a pending order. CartFlow reserves the items before opening Stripe's hosted test checkout.
2. **Get a receipt.** The order page shows the items, SGD total, and payment status. A verified Stripe event marks the order paid. The browser can then display the confirmation.
3. **Review the sale.** The merchant dashboard shows order status, Stripe session references, and sales totals. Pending orders are flagged after an hour, and pending or expired orders do not count toward sales.

| Customer receipt | Merchant sales |
| --- | --- |
| ![Paid order receipt with the purchased item and total](docs/screenshots/receipt.png) | ![Merchant Sales tab with revenue, order count, and top products](docs/screenshots/merchant-sales.png) |

Screenshots use sample sandbox data.

## Customer order history and refunds

**My orders** shows past purchases, dates, totals, and payment or refund status. Customers can open a receipt, send a refund request, and check its progress. The merchant approves or declines the request, and Stripe reports the outcome of an approved refund.

![My orders showing a refunded purchase and a paid purchase, with status filters](docs/screenshots/my-orders.png)

New checkouts require a customer account. Orders are assigned to that account and are available from **My orders** after signing in on another device. Earlier guest receipts remain readable with their original browser-saved keys until those keys are cleared. Historical records without a receipt key are available to merchants only.

## Engineering decisions

| Scenario | What CartFlow does |
| --- | --- |
| Checkout request is retried | Reuses the same order and Stripe session for the same cart and idempotency key. PostgreSQL row locks prevent overlapping purchases from overselling stock. |
| Stripe delivers an event twice | Verifies the webhook signature, matches the Stripe session and amount to the order, and applies the order state change once. |
| Payment is abandoned | Releases stock only after Stripe confirms the session expired. |
| A webhook or session creation response is missed | The reconciliation command checks Stripe directly. It recovers matched payments or expirations and flags ambiguous matches for review while keeping their stock reserved. |

## Run locally

You need Python, Node.js, PostgreSQL, the Stripe CLI, and a Stripe sandbox. From the repository root, create a virtual environment and install dependencies:

```sh
python -m venv .venv
# Activate .venv in your shell, then run:
python -m pip install -r requirements.txt
cd frontend
npm ci
cd ..
```

Create a local PostgreSQL database named `cartflow` and apply [sql/schema.sql](sql/schema.sql). For an existing CartFlow database, apply any outstanding [migrations](sql/migrations) in order instead. On a fresh database, add sample inventory:

```sql
INSERT INTO products (name, price_cents, stock)
VALUES ('Keyboard', 5900, 10), ('Mouse', 2500, 15);
```

Sign in to the Stripe CLI and start forwarding test events. Leave this terminal running.

```sh
stripe login
stripe listen --events checkout.session.completed,checkout.session.expired,refund.created,refund.updated,refund.failed --forward-to 127.0.0.1:8000/webhooks/stripe
```

Create an ignored `.env` file in the repository root. Use the sandbox API key from Stripe and the signing secret printed by the listener. Generate a separate merchant key with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

```dotenv
DB_HOST=127.0.0.1
DB_PORT=5432
DB_NAME=cartflow
DB_USER=postgres
DB_PASSWORD=your_local_password
STRIPE_SECRET_KEY=sk_test_...
STRIPE_WEBHOOK_SECRET=whsec_...
CHECKOUT_RETURN_ORIGIN=http://localhost:5173
MERCHANT_ACCESS_KEY=your_generated_key
```

Run the API and storefront in separate terminals:

```sh
python -m uvicorn main:app --port 8000
```

```sh
cd frontend
npm run dev
```

Open `http://localhost:5173`, add an item to the cart, and create a customer
account or sign in before checking out. The cart stays in the browser tab.
Pay with `4242 4242 4242 4242`, a future expiry date, and any three-digit CVC.
On return, look for **Payment confirmed**. Open **My orders** for customer
history or **Merchant > Sales** with the merchant access key for sales data.

Apply migration 007 to existing databases. This account flow uses revocable
cookie sessions and requires HTTPS for public deployments. Account email
verification, password recovery, and login throttling are not implemented.

### Refund a sandbox payment

Apply migrations 004 and 005 to existing databases that need them. After a
sandbox payment is confirmed, open its private receipt and choose
**Request a refund**. Enter a reason and submit it. The request is saved
in PostgreSQL and does not call Stripe.

Open **Merchant > Orders**, select **Refunds awaiting review**, and open
the order. You can decline it or choose **Approve and refund** and confirm.
Approval records the decision and starts a full Stripe refund. The receipt
shows the review decision separately from the refund outcome. Stripe
webhooks update the outcome, and **Check Stripe refund** still works for a
pending refund. Refresh the merchant list after a decision to update the
review queue.

CartFlow supports one request and one full sandbox refund per eligible
order. Merchants can also issue a refund directly when no customer request
exists. Inventory is handled separately. **Merchant > Sales** shows gross
sales, successful refunds, and net sales. Daily sales and top products are
gross figures.

### Merchant ledger and simulated payouts

Apply migration 006 to existing databases. It brings previously paid orders
and successful refunds into the journal. Open **Merchant > Ledger & payouts**
to inspect balances and trace a posting to its order.

- A verified payment credits the available balance immediately in this demo.
  A simulated 3% fee, rounded to the nearest cent, reduces that balance.
- A successful refund debits the merchant balance. The demo fee remains
  charged. A failed refund that previously succeeded adds a reversing entry.
- Reserve part of the available balance to start a simulated payout. **Simulate
  success** closes the reservation as settled, and **Simulate failure** releases
  it. Neither button sends money to a bank.

Every journal row records equal debit and credit amounts. Balance changes and
their source records commit together. PostgreSQL serializes balance changes so
two payout requests cannot reserve the same funds. If a refund brings available
funds below zero, future payments reduce the shortfall and new payouts are
blocked until there is sufficient balance.

### Checkout recovery

Apply migration 008 to existing databases before restarting the API. With
a Stripe sandbox secret key configured, the API checks up to 25 pending
orders each pass. It starts on boot and waits 60 seconds between passes by
default. Set `CHECKOUT_RECONCILE_INTERVAL_SECONDS` to change the interval,
or set it to `0` to disable the worker. A PostgreSQL advisory lock lets one
API worker or CLI command run a recovery pass at a time.

Recovery marks Stripe-confirmed payments as paid and restores stock only
for checkouts Stripe confirms expired. An open checkout keeps its stock
reserved. Ambiguous matches and inconsistent Stripe records appear as
**Checkout needs review** in Merchant Orders. Flagged orders are checked
less often, and the manual `python reconcile_checkout.py` command can check
them on demand. Orders missing a saved Stripe session become eligible
after the one-hour Stripe retry window.

To try recovery, stop the local webhook listener, start an unpaid sandbox
checkout, and expire its Stripe session with
`stripe post /v1/checkout/sessions/cs_test_.../expire`. Refresh **My orders**
after a worker pass and verify that the checkout shows **Expired**. Then
restart the webhook listener.

### Tests

Create a dedicated `cartflow_test` database using the same PostgreSQL credentials and apply the current schema. The test fixture resets and seeds that database. The backend tests mock Stripe session API calls and exercise signed webhook handling locally.

```sh
python -m pip install pytest
python -m pytest
```

```sh
cd frontend
npm run build
npm run lint
```
