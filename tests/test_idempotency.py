from conftest import with_delivery

import os
from uuid import uuid4


def test_retry_does_not_create_another_order(order_test_client, stripe_checkout):
    headers = {"Idempotency-Key": str(uuid4())}
    payload = {
        "items": [
            {"product_id": 1, "quantity": 2},
        ]
    }

    first = order_test_client.post(
        "/checkout", json=with_delivery(payload), headers=headers,
    )
    second = order_test_client.post(
        "/checkout", json=with_delivery(payload), headers=headers,
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json() == second.json()

    stock = order_test_client.get("/products/1/stock")
    assert stock.json()["stock"] == 8

    summary = order_test_client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]})
    assert summary.json()["totals"]["order_count"] == 0

    # Reusing the key for a different purchase must fail.
    changed = order_test_client.post(
        "/checkout",
        headers=headers,
        json=with_delivery({
            "items": [
                {"product_id": 1, "quantity": 3},
            ]
        }),
    )

    assert changed.status_code == 409

    stock = order_test_client.get("/products/1/stock")
    assert stock.json()["stock"] == 8