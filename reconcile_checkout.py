"""Recover pending orders from Stripe Checkout Session status."""

import os
from datetime import datetime, timedelta, timezone

import stripe
from fastapi import HTTPException

import main as checkout


def reconcile_pending_orders(sessions, *, limit=None, should_stop=None):
    cutoff = datetime.now(timezone.utc) - checkout.CHECKOUT_CREATION_WINDOW
    with checkout.get_connection() as connection:
        # Hold a session lock for the pass, so API workers and the CLI do not
        # query Stripe for the same batch. Closing the connection releases it.
        connection.autocommit = True
        locked = connection.execute(
            "SELECT pg_try_advisory_lock(724503, 2) AS acquired"
        ).fetchone()["acquired"]
        if not locked:
            return {}

        pending_orders = connection.execute(
            """
            SELECT o.id, o.created_at, o.total_cents, o.stripe_session_id, c.idempotency_key
            FROM orders AS o
            JOIN checkout_requests AS c ON c.order_id = o.id
            WHERE o.status = 'pending_payment'
              AND c.request_payload->>'initial_status' = 'pending_payment'
              AND (o.stripe_session_id IS NOT NULL OR o.created_at <= %s)
              AND (
                  %s::INT IS NULL OR o.checkout_review_reason IS NULL
                  OR o.checkout_checked_at < CURRENT_TIMESTAMP - INTERVAL '15 minutes'
              )
            ORDER BY COALESCE(o.checkout_checked_at, o.created_at), o.id
            LIMIT %s
            """,
            (cutoff, limit, limit),
        ).fetchall()

        results = {}
        for order in pending_orders:
            if should_stop is not None and should_stop():
                break
            reason = None
            try:
                outcome = reconcile_order(sessions, order)
                if outcome.startswith("review required: "):
                    reason = outcome.removeprefix("review required: ")
            except (stripe.StripeError, HTTPException) as error:
                outcome = f"error ({type(error).__name__})"
                if isinstance(error, HTTPException):
                    reason = str(error.detail)
                elif getattr(error, "code", None) == "resource_missing":
                    reason = "Saved Stripe session could not be found"
                else:
                    # Preserve prior review flags during temporary provider faults.
                    connection.execute(
                        "UPDATE orders SET checkout_checked_at = CURRENT_TIMESTAMP "
                        "WHERE id = %s AND status = 'pending_payment'",
                        (order["id"],),
                    )
                    results[order["id"]] = outcome
                    continue

            connection.execute(
                """
                UPDATE orders SET checkout_checked_at = CURRENT_TIMESTAMP, checkout_review_reason = %s
                WHERE id = %s AND status = 'pending_payment'
                """,
                (reason, order["id"]),
            )
            results[order["id"]] = outcome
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
        latest = order["created_at"] + checkout.CHECKOUT_CREATION_WINDOW + timedelta(minutes=5)
        page = sessions.list({
            "created": {"gte": int(earliest.timestamp()), "lte": int(latest.timestamp())},
            "limit": 100,
        })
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

    if session.get("currency") != checkout.CHECKOUT_CURRENCY or session.get("amount_total") != order["total_cents"]:
        raise HTTPException(status_code=409, detail="Stripe amount or currency does not match the order")

    if not session_id:
        with checkout.get_connection() as connection:
            connection.execute(
                """
                UPDATE orders SET stripe_session_id = %s, stripe_checkout_url = %s
                WHERE id = %s AND stripe_session_id IS NULL
                """,
                (session["id"], session.get("url"), order["id"]),
            )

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
        print("No pending Stripe orders were processed in this pass.")
    for order_id, outcome in results.items():
        print(f"Order #{order_id}: {outcome}")
    return int(any(outcome.startswith("error") for outcome in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
