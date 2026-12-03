import os
from uuid import uuid4

import main
from conftest import with_delivery


def test_delivery_address_and_shipping_lifecycle(order_test_client, stripe_checkout):
    client = order_test_client
    headers = {"Idempotency-Key": str(uuid4())}
    items = {"items": [{"product_id": 1, "quantity": 1}]}
    assert client.post("/checkout", headers=headers, json=items).status_code == 422
    bad = with_delivery(items)
    bad["delivery_address"]["postal_code"] = "123"
    assert client.post("/checkout", headers=headers, json=bad).status_code == 422

    payload = with_delivery(items)
    result = client.post("/checkout", headers=headers, json=payload)
    assert result.status_code == 201
    assert client.post("/checkout", headers=headers, json=payload).json() == result.json()
    changed = with_delivery(items)
    changed["delivery_address"]["line1"] = "2 Demo Street"
    assert client.post("/checkout", headers=headers, json=changed).status_code == 409
    assert len(stripe_checkout) == 1
    assert "1 Demo Street" not in str(stripe_checkout[0][0])
    order_id = result.json()["order_id"]
    receipt = f"/orders/{order_id}"
    ship = f"/merchant/orders/{order_id}/shipment"
    merchant = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    tracking = {"carrier": "Demo Post", "tracking_number": "DEMO-001"}

    assert client.get(receipt).json()["delivery_address"]["line1"] == "1 Demo Street"
    assert client.get(receipt).json()["fulfilment_status"] == "awaiting_payment"
    assert client.post(ship, json=tracking).status_code == 401
    assert client.post(ship, headers=merchant, json=tracking).status_code == 409
    queue = "/merchant/orders?ready_to_ship=true"
    assert client.get(queue, headers=merchant).json()["orders"] == []

    main.confirm_order_payment(order_id, amount_cents=5900)
    queued = client.get(queue, headers=merchant).json()["orders"]
    assert [(row["id"], row["fulfilment_status"]) for row in queued] == [(order_id, "ready_to_ship")]
    assert "delivery_address" not in queued[0]

    shipped = client.post(ship, headers=merchant, json=tracking)
    assert shipped.status_code == 200
    assert client.post(ship, headers=merchant, json=tracking).json() == shipped.json()
    assert client.post(ship, headers=merchant, json={**tracking, "tracking_number": "DIFFERENT"}).status_code == 409
    assert client.get(queue, headers=merchant).json()["orders"] == []
    order = client.get(receipt).json()
    assert order["status"] == "paid" and order["fulfilment_status"] == "shipped"
    assert order["shipment"] == shipped.json()
    history = client.get("/account/orders").json()["orders"][0]
    assert history["fulfilment_status"] == "shipped"
    assert "delivery_address" not in history


def test_refund_review_holds_unshipped_order(order_test_client, stripe_checkout):
    client = order_test_client
    result = client.post(
        "/checkout", headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({"items": [{"product_id": 1, "quantity": 1}]}),
    )
    order_id = result.json()["order_id"]
    main.confirm_order_payment(order_id, amount_cents=5900)
    receipt = f"/orders/{order_id}"
    assert client.post(f"{receipt}/refund-request", json={"reason": "Cancel this order"}).status_code == 200
    merchant = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    assert client.get(receipt).json()["fulfilment_status"] == "on_hold"
    assert client.post(
        f"/merchant/orders/{order_id}/shipment", headers=merchant,
        json={"carrier": "Demo Post", "tracking_number": "HELD"},
    ).status_code == 409
    assert client.post(f"/merchant/orders/{order_id}/refund-request/decline", headers=merchant).status_code == 200
    assert client.get(receipt).json()["fulfilment_status"] == "ready_to_ship"
