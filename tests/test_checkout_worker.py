from conftest import with_delivery

import os
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import main
from reconcile_checkout import reconcile_pending_orders


@pytest.mark.parametrize(("stripe_status", "payment_status", "outcome", "stock"), [
    ("complete", "paid", "paid", 8),
    ("expired", "unpaid", "expired", 10),
])
def test_worker_recovers_without_webhooks(
    order_test_client, stripe_checkout, monkeypatch,
    stripe_status, payment_status, outcome, stock,
):
    checkout = order_test_client.post(
        "/checkout",
        headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({"items": [{"product_id": 1, "quantity": 2}]}),
    )
    assert checkout.status_code == 201
    order_id = checkout.json()["order_id"]
    metadata = stripe_checkout[0][0]["metadata"]

    def retrieve(session_id):
        return SimpleNamespace(to_dict=lambda: {
            "id": session_id, "metadata": metadata, "status": stripe_status,
            "payment_status": payment_status, "currency": "sgd",
            "amount_total": 11800, "livemode": False,
        })

    provider = SimpleNamespace(v1=SimpleNamespace(
        checkout=SimpleNamespace(sessions=SimpleNamespace(retrieve=retrieve)),
    ))
    monkeypatch.setattr(main.stripe, "StripeClient", lambda *args, **kwargs: provider)
    monkeypatch.setenv("CHECKOUT_RECONCILE_INTERVAL_SECONDS", "1")
    with TestClient(main.app):
        for _ in range(50):
            order = order_test_client.get(f"/orders/{order_id}").json()
            if order["status"] == outcome:
                break
            time.sleep(0.1)
        assert order["status"] == outcome
        assert order_test_client.get("/products/1/stock").json()["stock"] == stock


def test_existing_worker_lock_skips_other_passes(order_test_client):
    with main.get_connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(724503, 2)")
        assert reconcile_pending_orders(SimpleNamespace()) == {}


def test_unmatched_session_appears_in_merchant_review(order_test_client):
    order = main.reserve_order(
        main.CreateOrderRequest(items=[{"product_id": 1, "quantity": 2}]), uuid4(),
    )
    with main.get_connection() as connection:
        connection.execute(
            "UPDATE orders SET created_at = created_at - INTERVAL '2 hours' WHERE id = %s",
            (order["id"],),
        )
    calls = []

    def list_sessions(params):
        calls.append(params)
        return SimpleNamespace(auto_paging_iter=lambda: iter(()))

    sessions = SimpleNamespace(list=list_sessions)
    assert reconcile_pending_orders(sessions, limit=25) == {
        order["id"]: "review required: no Stripe session found",
    }
    assert reconcile_pending_orders(sessions, limit=25) == {}
    assert len(calls) == 1

    headers = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    rows = order_test_client.get("/merchant/orders", headers=headers).json()["orders"]
    assert rows[0]["checkout_review_reason"] == "no Stripe session found"
    assert rows[0]["status"] == "pending_payment"
    assert order_test_client.get("/products/1/stock").json()["stock"] == 8

