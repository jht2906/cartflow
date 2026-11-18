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
    response = client.post("/orders", json=payload)

    assert response.status_code == 422