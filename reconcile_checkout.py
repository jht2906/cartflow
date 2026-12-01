"""Recover pending orders from Stripe Checkout Session status."""

import os
from datetime import datetime, timedelta, timezone

import stripe
from fastapi import HTTPException

import main as checkout


def reconcile_pending_orders(sessions):
    cutoff = datetime.now(timezone.utc) - checkout.CHECKOUT_CREATION_WINDOW
    with checkout.get_connection() as connection:
        pending_orders = connection.execute(
            """
            SELECT o.id, o.created_at, o.stripe_session_id, c.idempotency_key
            FROM orders AS o
            JOIN checkout_requests AS c ON c.order_id = o.id
            WHERE o.status = 'pending_payment'
              AND c.request_payload->>'initial_status' = 'pending_payment'
              AND (o.stripe_session_id IS NOT NULL OR o.created_at <= %s)
            ORDER BY o.id
            """,
            (cutoff,),
        ).fetchall()

    results = {}
    for order in pending_orders:
        try:
            results[order["id"]] = reconcile_order(sessions, order)
        except (stripe.StripeError, HTTPException) as error:
            # Keep processing other orders without printing provider payloads.
            results[order["id"]] = f"error ({type(error).__name__})"
    return results


def reconcile_order(sessions, order):
    session_id = order["stripe_session_id"]
    if session_id:
        session = sessions.retrieve(session_id).to_dict()
        if session.get("id") != session_id:
            raise HTTPException(status_code=409, detail="Unexpected Stripe session")
    else:
        # A timeout can lose the response even if Stripe created the session.
        # Permit clock skew when looking up sessions created near the order.
        earliest = order["created_at"] - timedelta(minutes=5)
        matches = []
        page = sessions.list({"created": {"gte": int(earliest.timestamp())}, "limit": 100})
        for candidate in page.auto_paging_iter():
            data = candidate.to_dict()
            metadata = data.get("metadata") or {}
            if metadata.get("cartflow_checkout_key") == str(order["idempotency_key"]):
                matches.append(data)
                if len(matches) > 1:
                    return "review required: multiple Stripe sessions"
        if not matches:
            return "review required: no Stripe session found"
        session = matches[0]

    metadata = session.get("metadata") or {}
    if (
        session.get("livemode") is not False
        or metadata.get("cartflow_checkout_key") != str(order["idempotency_key"])
        or metadata.get("cartflow_order_id") != str(order["id"])
    ):
        raise HTTPException(status_code=409, detail="Stripe session does not match the order")

    if session.get("status") in {"expired", "complete"}:
        decision = checkout.apply_stripe_session(session, expired=session["status"] == "expired")
        if decision:
            # A webhook may already have changed this order in parallel.
            with checkout.get_connection() as connection:
                return connection.execute(
                    "SELECT status FROM orders WHERE id = %s",
                    (order["id"],),
                ).fetchone()["status"]
    return "pending"


def main():
    key = os.getenv("STRIPE_SECRET_KEY", "")
    if not key.startswith("sk_test_"):
        raise SystemExit("Set STRIPE_SECRET_KEY to your Stripe sandbox secret key.")

    client = stripe.StripeClient(key, http_client=stripe.RequestsClient(timeout=10))
    results = reconcile_pending_orders(client.v1.checkout.sessions)
    if not results:
        print("No pending Stripe orders are ready for reconciliation.")
    for order_id, outcome in results.items():
        print(f"Order #{order_id}: {outcome}")
    return int(any(outcome.startswith("error") for outcome in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
