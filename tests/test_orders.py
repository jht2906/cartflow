import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


@pytest.mark.parametrize(
    "payload",
    [
        # An order must contain at least one item.
        {"items": []},

        # Quantities must be positive.
        {"items": [{"product_id": 1, "quantity": 0}]},
        {"items": [{"product_id": 1, "quantity": -1}]},

        # Each product must appear only once.
        {
            "items": [
                {"product_id": 1, "quantity": 1},
                {"product_id": 1, "quantity": 2},
            ]
        },
    ],
    ids=["empty-order", "zero-quantity", "negative-quantity", "duplicate-product"],
)
def test_invalid_order_is_rejected(payload):
    response = client.post(
        "/checkout", json=payload, headers={"Idempotency-Key": str(uuid4())},
    )

    assert response.status_code == 422

def test_legacy_order_creation_route_is_unavailable(order_test_client):
    response = order_test_client.post(
        "/orders", json={"items": [{"product_id": 1, "quantity": 1}]},
    )
    assert response.status_code == 404
    assert order_test_client.get("/products/1/stock").json()["stock"] == 10
    assert order_test_client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}).json()["totals"]["order_count"] == 0
