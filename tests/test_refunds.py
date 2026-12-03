from conftest import with_delivery

import hashlib
import hmac
import json
import os
import time

from types import SimpleNamespace
from uuid import uuid4

import pytest
import stripe
from fastapi.testclient import TestClient

import main


@pytest.fixture
def refundable_order(order_test_client, stripe_checkout, monkeypatch):
    access_key = str(uuid4())
    checkout = order_test_client.post(
        "/checkout",
        headers={"Idempotency-Key": access_key},
        json=with_delivery({"items": [{"product_id": 1, "quantity": 2}]}),
    )
    order_id = checkout.json()["order_id"]
    main.confirm_order_payment(order_id, amount_cents=11800)

    def retrieve_session(session_id):
        return SimpleNamespace(to_dict=lambda: {
            "id": session_id,
            "livemode": False,
            "payment_status": "paid",
            "amount_total": 11800,
            "currency": "sgd",
            "payment_intent": "pi_cartflow",
        })

    refunds = SimpleNamespace()
    client = SimpleNamespace(v1=SimpleNamespace(
        checkout=SimpleNamespace(sessions=SimpleNamespace(retrieve=retrieve_session)),
        refunds=refunds,
    ))
    monkeypatch.setattr(main.stripe, "StripeClient", lambda *args, **kwargs: client)
    return order_id, access_key, refunds


def test_refund_retries_and_updates_sales(order_test_client, refundable_order):
    client = order_test_client
    order_id, access_key, refunds = refundable_order
    path = f"/merchant/orders/{order_id}/refund"
    headers = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    calls = []
    state = {}

    def create(params, *, options):
        calls.append(options["idempotency_key"])
        if len(calls) == 1:
            raise stripe.APIConnectionError("checkout connection interrupted")
        state.update({
            "id": "re_cartflow",
            "amount": params["amount"],
            "payment_intent": params["payment_intent"],
            "metadata": params["metadata"],
            "currency": "sgd",
            "status": "pending",
        })
        return SimpleNamespace(to_dict=state.copy)

    def retrieve(refund_id):
        assert refund_id == "re_cartflow"
        return SimpleNamespace(to_dict=lambda: {**state, "status": "succeeded"})

    refunds.create = create
    refunds.retrieve = retrieve

    assert client.post(path).status_code == 401
    assert client.post(path, headers=headers).status_code == 502
    order_path = f"/orders/{order_id}"
    order_headers = {"Order-Access-Key": access_key}
    assert client.get(order_path, headers=order_headers).json()["refund"]["status"] == "requested"
    assert client.post(path, headers=headers).json()["status"] == "pending"
    assert calls[0] == calls[1]
    pending_sales = client.get("/analytics/summary", headers=headers).json()
    assert pending_sales["refunds"] == {"refunded_cents": 0, "net_sales_cents": 11800}

    completed = client.post(path, headers=headers).json()
    assert completed["status"] == "succeeded"
    assert client.post(path, headers=headers).json() == completed
    assert len(calls) == 2

    order = client.get(order_path, headers=order_headers).json()
    assert order["status"] == "paid"
    assert order["refund"] == completed
    assert client.get("/products/1/stock").json()["stock"] == 8
    sales = client.get("/analytics/summary", headers=headers).json()
    assert sales["totals"]["total_sales_cents"] == 11800
    assert sales["refunds"] == {"refunded_cents": 11800, "net_sales_cents": 0}


def test_unpaid_order_cannot_be_refunded(order_test_client, stripe_checkout):
    client = order_test_client
    checkout = client.post(
        "/checkout",
        headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({"items": [{"product_id": 1, "quantity": 1}]}),
    )
    order_id = checkout.json()["order_id"]
    result = client.post(
        f"/merchant/orders/{order_id}/refund",
        headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]},
    )
    assert result.status_code == 409
    with main.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) AS count FROM order_refunds").fetchone()["count"] == 0



def send_refund_event(client, event_type, payload, *, valid_signature=True):
    raw = json.dumps({
        "object": "event",
        "type": event_type,
        "livemode": False,
        "data": {"object": {"object": "refund", **payload}},
    })
    timestamp = int(time.time())
    secret = os.environ["STRIPE_WEBHOOK_SECRET"] if valid_signature else "wrong"
    signature = hmac.new(secret.encode(), f"{timestamp}.{raw}".encode(), hashlib.sha256)
    return client.post(
        "/webhooks/stripe",
        content=raw,
        headers={"Stripe-Signature": f"t={timestamp},v1={signature.hexdigest()}"},
    )


def test_refund_webhook_recovers_lost_response_and_reads_current_status(
    order_test_client, refundable_order,
):
    client = order_test_client
    order_id, access_key, refunds = refundable_order
    headers = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    order_path = f"/orders/{order_id}"
    order_headers = {"Order-Access-Key": access_key}
    provider_refund = {}

    def lost_response(params, *, options):
        provider_refund.update(
            id="re_cartflow", amount=params["amount"], metadata=params["metadata"],
            payment_intent=params["payment_intent"], currency="sgd", status="pending",
        )
        raise stripe.APIConnectionError("Stripe response lost")

    def retrieve(refund_id):
        assert refund_id == provider_refund["id"]
        return SimpleNamespace(to_dict=provider_refund.copy)

    refunds.create = lost_response
    refunds.retrieve = retrieve

    assert client.post(f"/merchant/orders/{order_id}/refund", headers=headers).status_code == 502
    delayed_event = provider_refund.copy()
    provider_refund["status"] = "succeeded"

    assert send_refund_event(
        client, "refund.updated", delayed_event, valid_signature=False,
    ).status_code == 400
    assert client.get(order_path, headers=order_headers).json()["refund"]["status"] == "requested"

    assert send_refund_event(client, "refund.updated", delayed_event).status_code == 200
    completed = client.get(order_path, headers=order_headers).json()["refund"]
    assert completed["status"] == "succeeded"
    assert send_refund_event(client, "refund.created", delayed_event).status_code == 200
    assert client.get(order_path, headers=order_headers).json()["refund"] == completed
    assert client.get("/analytics/summary", headers=headers).json()["refunds"] == {
        "refunded_cents": 11800,
        "net_sales_cents": 0,
    }

    ledger = client.get("/merchant/ledger", headers=headers).json()
    assert ledger["available_cents"] == -354
    assert sum(entry["kind"] == "refund" for entry in ledger["entries"]) == 1

    provider_refund["status"] = "failed"
    assert send_refund_event(client, "refund.failed", provider_refund).status_code == 200
    assert client.get(order_path, headers=order_headers).json()["refund"]["status"] == "failed"
    ledger = client.get("/merchant/ledger", headers=headers).json()
    assert ledger["available_cents"] == 11446
    assert sum(entry["kind"] == "refund_reversal" for entry in ledger["entries"]) == 1
    assert client.get("/analytics/summary", headers=headers).json()["refunds"] == {
        "refunded_cents": 0,
        "net_sales_cents": 11800,
    }


def test_customer_request_is_private_and_merchant_approval_issues_refund(
    order_test_client, refundable_order,
):
    client = order_test_client
    order_id, access_key, refunds = refundable_order
    receipt = f"/orders/{order_id}"
    request_path = f"{receipt}/refund-request"
    merchant_path = f"/merchant/orders/{order_id}"
    customer = {"Order-Access-Key": access_key}
    merchant = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    calls = []

    def create(params, *, options):
        calls.append(options["idempotency_key"])
        return SimpleNamespace(to_dict=lambda: {
            **params, "id": "re_cartflow", "currency": "sgd", "status": "succeeded",
        })

    refunds.create = create
    assert client.get(receipt, headers=customer).json()["can_request_refund"]
    with TestClient(main.app) as anonymous:
        assert anonymous.post(request_path, headers=customer, json={"reason": "Changed my mind"}).status_code == 404
    assert client.post(request_path, headers=customer, json={"reason": "  "}).status_code == 422
    assert client.post(request_path, headers=customer, json={"reason": "x" * 501}).status_code == 422

    body = {"reason": " Changed my mind "}
    first = client.post(request_path, headers=customer, json=body)
    assert first.status_code == 200
    assert first.json()["reason"] == "Changed my mind"
    assert first.json()["status"] == "pending"
    assert client.post(request_path, headers=customer, json=body).json() == first.json()
    assert client.post(request_path, headers=customer, json={"reason": "Other"}).status_code == 409
    assert client.get(receipt, headers=customer).json()["refund"] is None
    assert calls == []

    assert client.post(f"{merchant_path}/refund", headers=customer).status_code == 401
    review = client.get("/merchant/orders?refund_review=true", headers=merchant).json()["orders"]
    assert [(row["id"], row["refund_request_status"]) for row in review] == [(order_id, "pending")]
    assert "reason" not in review[0]
    assert client.get(merchant_path, headers=merchant).json()["refund_request"] == first.json()

    assert client.post(f"{merchant_path}/refund", headers=merchant).json()["status"] == "succeeded"
    assert client.post(f"{merchant_path}/refund", headers=merchant).status_code == 200
    assert len(calls) == 1
    paid_receipt = client.get(receipt, headers=customer).json()
    assert paid_receipt["refund_request"]["status"] == "approved"
    assert paid_receipt["refund_request"]["reviewed_at"]
    assert paid_receipt["refund"]["status"] == "succeeded"
    row = client.get("/merchant/orders", headers=merchant).json()["orders"][0]
    assert row["status"] == "paid"
    assert row["refund_status"] == "succeeded"
    assert client.post(f"{merchant_path}/refund-request/decline", headers=merchant).status_code == 409
    assert client.get("/merchant/orders?refund_review=true", headers=merchant).json()["orders"] == []


def test_merchant_can_decline_without_issuing_a_refund(order_test_client, refundable_order):
    client = order_test_client
    order_id, access_key, _ = refundable_order
    receipt = f"/orders/{order_id}"
    customer = {"Order-Access-Key": access_key}
    merchant = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    merchant_path = f"/merchant/orders/{order_id}"
    assert client.post(
        f"{receipt}/refund-request", headers=customer, json={"reason": "Ordered by mistake"},
    ).status_code == 200
    decline = f"{merchant_path}/refund-request/decline"
    assert client.post(decline, headers=customer).status_code == 401
    first = client.post(decline, headers=merchant)
    assert first.json()["status"] == "declined"
    assert client.post(decline, headers=merchant).json() == first.json()
    assert client.post(f"{merchant_path}/refund", headers=merchant).status_code == 409
    result = client.get(receipt, headers=customer).json()
    assert result["refund_request"]["status"] == "declined"
    assert result["refund"] is None and not result["can_request_refund"]
    assert client.get("/products/1/stock").json()["stock"] == 8

