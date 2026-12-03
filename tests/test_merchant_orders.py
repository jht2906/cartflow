from conftest import with_delivery


import secrets
from uuid import uuid4

import main


def test_merchant_orders_require_configured_key(order_test_client, monkeypatch):
    monkeypatch.delenv("MERCHANT_ACCESS_KEY", raising=False)
    client = order_test_client
    assert client.get("/merchant/orders").status_code == 503

    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("MERCHANT_ACCESS_KEY", key)
    assert client.get("/merchant/orders").status_code == 401
    assert client.get("/analytics/summary").status_code == 401
    assert client.get(
        "/merchant/orders/1", headers={"Merchant-Access-Key": "incorrect"},
    ).status_code == 401
    assert client.get(
        "/merchant/orders/1", headers={"Merchant-Access-Key": key},
    ).status_code == 404


def test_merchant_filters_and_opens_old_pending_order(
    order_test_client, stripe_checkout, monkeypatch,
):
    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("MERCHANT_ACCESS_KEY", key)
    client = order_test_client
    checkout = client.post(
        "/checkout",
        headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({"items": [{"product_id": 1, "quantity": 2}]}),
    )
    assert checkout.status_code == 201
    order_id = checkout.json()["order_id"]
    headers = {"Merchant-Access-Key": key}

    with main.get_connection() as connection:
        connection.execute(
            "UPDATE orders SET created_at = created_at - INTERVAL '2 hours' WHERE id = %s",
            (order_id,),
        )

    pending = client.get("/merchant/orders?status=pending_payment", headers=headers)
    assert pending.status_code == 200
    assert pending.headers["Cache-Control"] == "private, no-store"
    assert [(order["id"], order["needs_attention"]) for order in pending.json()["orders"]] == [
        (order_id, True),
    ]

    detail = client.get(f"/merchant/orders/{order_id}", headers=headers).json()
    assert detail["stripe_session_id"] == "cs_test_cartflow_1"
    assert detail["total_cents"] == 11800
    assert detail["items"][0]["name"] == "Keyboard"
    assert "access_key" not in detail and "checkout_url" not in detail

    main.confirm_order_payment(order_id, amount_cents=11800)
    assert client.get("/merchant/orders?status=pending_payment", headers=headers).json()["orders"] == []
    paid = client.get("/merchant/orders?status=paid", headers=headers).json()["orders"]
    assert len(paid) == 1 and paid[0]["id"] == order_id and paid[0]["paid_at"]
    assert not paid[0]["needs_attention"]


def test_merchant_order_pages_do_not_overlap(order_test_client, monkeypatch):
    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("MERCHANT_ACCESS_KEY", key)
    with main.get_connection() as connection:
        connection.execute("INSERT INTO orders (total_cents) SELECT n FROM generate_series(1, 26) AS n")
    headers = {"Merchant-Access-Key": key}
    first = order_test_client.get("/merchant/orders", headers=headers).json()
    second = order_test_client.get(
        "/merchant/orders", params={"before_id": first["next_before_id"]}, headers=headers,
    ).json()
    assert len(first["orders"]) == 25
    assert [row["id"] for row in second["orders"]] == [1]
    assert second["next_before_id"] is None

