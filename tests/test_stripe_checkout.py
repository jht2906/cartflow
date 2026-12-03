from conftest import with_delivery

import os

import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

import main
from reconcile_checkout import reconcile_pending_orders


def webhook(client, metadata, event_type, *, amount=11800, currency="sgd", valid=True):
    payload = json.dumps({
        "object": "event",
        "type": event_type,
        "livemode": False,
        "data": {"object": {
            "object": "checkout.session",
            "id": "cs_test_cartflow_1",
            "metadata": metadata,
            "currency": currency,
            "amount_total": amount,
            "payment_status": "paid" if event_type.endswith("completed") else "unpaid",
        }},
    })
    timestamp = int(time.time())
    secret = b"whsec_cartflow_test" if valid else b"wrong"
    signature = hmac.new(secret, f"{timestamp}.{payload}".encode(), hashlib.sha256)
    return client.post(
        "/webhooks/stripe",
        content=payload,
        headers={"Stripe-Signature": f"t={timestamp},v1={signature.hexdigest()}"},
    )


def start_checkout(client, key):
    return client.post(
        "/checkout",
        headers={"Idempotency-Key": key},
        json=with_delivery({"items": [{"product_id": 1, "quantity": 2}]}),
    )


def test_signed_payment_confirmation(order_test_client, stripe_checkout):
    client = order_test_client
    key = str(uuid4())
    first = start_checkout(client, key)
    assert first.status_code == 201
    assert start_checkout(client, key).json() == first.json()
    assert len(stripe_checkout) == 1
    params, options = stripe_checkout[0]
    assert options["idempotency_key"] == f"cartflow-checkout-{key}"
    assert params["line_items"][0]["price_data"]["unit_amount"] == 11800
    order = f"/orders/{first.json()['order_id']}"
    access = {"Order-Access-Key": key}
    event = "checkout.session.completed"

    assert webhook(client, params["metadata"], event, valid=False).status_code == 400
    assert webhook(client, params["metadata"], event, amount=1).status_code == 409
    assert webhook(client, params["metadata"], event, currency="usd").status_code == 409
    assert client.get(order, headers=access).json()["status"] == "pending_payment"
    assert client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}).json()["totals"]["order_count"] == 0
    assert webhook(client, params["metadata"], event).status_code == 200
    assert webhook(client, params["metadata"], event).status_code == 200
    paid_order = client.get(order, headers=access).json()
    assert paid_order["status"] == "paid"
    assert paid_order["paid_at"]
    assert paid_order["checkout_url"] is None
    assert client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}).json()["totals"] == {
        "order_count": 1,
        "total_sales_cents": 11800,
        "units_sold": 2,
    }
    assert start_checkout(client, key).json()["checkout_url"] is None
    assert client.get("/products/1/stock").json()["stock"] == 8


def test_signed_checkout_expiry(order_test_client, stripe_checkout):
    client = order_test_client
    key = str(uuid4())
    response = start_checkout(client, key)
    assert response.status_code == 201
    metadata = stripe_checkout[0][0]["metadata"]
    assert webhook(client, metadata, "checkout.session.expired").status_code == 200
    assert webhook(client, metadata, "checkout.session.expired").status_code == 200
    expired_order = client.get(
        f"/orders/{response.json()['order_id']}", headers={"Order-Access-Key": key},
    ).json()
    assert expired_order["status"] == "expired"
    assert expired_order["checkout_url"] is None
    assert client.get("/products/1/stock").json()["stock"] == 10



@pytest.mark.parametrize(
    ("status", "payment_status", "expected", "stock"),
    [
        ("expired", "unpaid", "expired", 10),
        ("complete", "paid", "paid", 8),
        ("complete", "unpaid", "pending", 8),
        ("open", "unpaid", "pending", 8),
    ],
)
def test_reconcile_recorded_session(
    order_test_client, stripe_checkout, status, payment_status, expected, stock,
):
    client = order_test_client
    checkout = start_checkout(client, str(uuid4())).json()
    metadata = stripe_checkout[0][0]["metadata"]
    session = SimpleNamespace(to_dict=lambda: {
        "id": "cs_test_cartflow_1",
        "metadata": metadata,
        "status": status,
        "payment_status": payment_status,
        "livemode": False,
        "currency": "sgd",
        "amount_total": 11800,
    })

    def retrieve(session_id):
        assert session_id == "cs_test_cartflow_1"
        return session

    sessions = SimpleNamespace(retrieve=retrieve)
    assert reconcile_pending_orders(sessions) == {checkout["order_id"]: expected}
    repeat = {checkout["order_id"]: "pending"} if expected == "pending" else {}
    assert reconcile_pending_orders(sessions) == repeat
    assert client.get("/products/1/stock").json()["stock"] == stock


def test_reconcile_lost_session_response(order_test_client):
    client = order_test_client
    key = uuid4()
    order = main.reserve_order(
        main.CreateOrderRequest(items=[{"product_id": 1, "quantity": 2}]), key,
    )
    with main.get_connection() as connection:
        connection.execute(
            "UPDATE orders SET created_at = created_at - INTERVAL '2 hours' WHERE id = %s",
            (order["id"],),
        )

    candidates = []
    sessions = SimpleNamespace(
        list=lambda params: SimpleNamespace(auto_paging_iter=lambda: iter(candidates)),
    )
    assert reconcile_pending_orders(sessions) == {
        order["id"]: "review required: no Stripe session found",
    }
    assert client.get("/products/1/stock").json()["stock"] == 8

    candidates.append(SimpleNamespace(to_dict=lambda: {
        "id": "cs_test_recovered",
        "metadata": {"cartflow_checkout_key": str(key), "cartflow_order_id": str(order["id"])},
        "status": "expired",
        "payment_status": "unpaid",
        "livemode": False,
        "currency": "sgd",
        "amount_total": 11800,
    }))
    assert reconcile_pending_orders(sessions) == {order["id"]: "expired"}
    assert client.get("/products/1/stock").json()["stock"] == 10


def test_reconcile_rejects_wrong_amount(order_test_client, stripe_checkout):
    client = order_test_client
    checkout = start_checkout(client, str(uuid4())).json()
    session = SimpleNamespace(to_dict=lambda: {
        "id": "cs_test_cartflow_1",
        "metadata": stripe_checkout[0][0]["metadata"],
        "status": "expired",
        "livemode": False,
        "currency": "sgd",
        "amount_total": 1,
    })
    assert reconcile_pending_orders(SimpleNamespace(retrieve=lambda _: session)) == {
        checkout["order_id"]: "error (HTTPException)",
    }
    assert client.get("/products/1/stock").json()["stock"] == 8
