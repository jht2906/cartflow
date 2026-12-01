
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

import main


@pytest.fixture
def stripe_checkout(monkeypatch):
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_cartflow")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_cartflow_test")
    monkeypatch.setenv("CHECKOUT_RETURN_ORIGIN", "http://localhost:5173")
    calls = []

    def create(params, *, options):
        calls.append((params, options))
        return SimpleNamespace(id="cs_test_cartflow", url="https://checkout.stripe.com/test")

    sessions = SimpleNamespace(create=create)
    client = SimpleNamespace(v1=SimpleNamespace(checkout=SimpleNamespace(sessions=sessions)))
    monkeypatch.setattr(main.stripe, "StripeClient", lambda *args, **kwargs: client)
    return calls


def webhook(client, metadata, event_type, *, amount=11800, currency="sgd", valid=True):
    payload = json.dumps({
        "object": "event",
        "type": event_type,
        "livemode": False,
        "data": {"object": {
            "object": "checkout.session",
            "id": "cs_test_cartflow",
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
        json={"items": [{"product_id": 1, "quantity": 2}]},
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
    event = "checkout.session.completed"

    assert webhook(client, params["metadata"], event, valid=False).status_code == 400
    assert webhook(client, params["metadata"], event, amount=1).status_code == 409
    assert webhook(client, params["metadata"], event, currency="usd").status_code == 409
    assert client.get(order).json()["status"] == "pending_payment"
    assert webhook(client, params["metadata"], event).status_code == 200
    assert webhook(client, params["metadata"], event).status_code == 200
    assert client.get(order).json()["status"] == "paid"
    assert start_checkout(client, key).json()["checkout_url"] is None
    assert client.get("/products/1/stock").json()["stock"] == 8


def test_signed_checkout_expiry(order_test_client, stripe_checkout):
    client = order_test_client
    response = start_checkout(client, str(uuid4()))
    assert response.status_code == 201
    metadata = stripe_checkout[0][0]["metadata"]
    assert webhook(client, metadata, "checkout.session.expired").status_code == 200
    assert webhook(client, metadata, "checkout.session.expired").status_code == 200
    assert client.get(f"/orders/{response.json()['order_id']}").json()["status"] == "expired"
    assert client.get("/products/1/stock").json()["stock"] == 10

