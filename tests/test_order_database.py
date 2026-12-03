from conftest import with_delivery

from uuid import uuid4

from fastapi.testclient import TestClient

import main


def read_database_state():
    with main.get_connection() as connection:
        products = connection.execute(
            "SELECT id, stock FROM products ORDER BY id"
        ).fetchall()

        order_count = connection.execute(
            "SELECT COUNT(*) AS count FROM orders"
        ).fetchone()["count"]

        item_count = connection.execute(
            "SELECT COUNT(*) AS count FROM order_items"
        ).fetchone()["count"]

    return {
        "products": products,
        "order_count": order_count,
        "item_count": item_count,
    }


def test_successful_order(order_test_client, stripe_checkout):
    key = str(uuid4())
    response = order_test_client.post(
        "/checkout",
        headers={"Idempotency-Key": key},
        json=with_delivery({
            "items": [
                {"product_id": 1, "quantity": 2},
                {"product_id": 2, "quantity": 1},
            ]
        }),
    )

    assert response.status_code == 201

    checkout = response.json()
    assert checkout["status"] == "pending_payment"

    order_path = f"/orders/{checkout['order_id']}"
    with TestClient(main.app) as anonymous:
        assert anonymous.get(order_path).status_code == 404
        assert anonymous.get(order_path, headers={"Order-Access-Key": key}).status_code == 404
    saved_response = order_test_client.get(order_path)
    assert saved_response.status_code == 200
    assert saved_response.json()["total_cents"] == 14300
    assert [item["name"] for item in saved_response.json()["items"]] == ["Keyboard", "Mouse"]
    assert saved_response.json()["currency"] == "SGD"
    assert saved_response.json()["checkout_url"] == checkout["checkout_url"]
    assert saved_response.headers["Cache-Control"] == "private, no-store"

    assert read_database_state() == {
        "products": [
            {"id": 1, "stock": 8},
            {"id": 2, "stock": 14},
        ],
        "order_count": 1,
        "item_count": 2,
    }


def test_insufficient_stock_changes_nothing(order_test_client, stripe_checkout):
    before = read_database_state()

    response = order_test_client.post(
        "/checkout",
        headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({
            "items": [
                {"product_id": 1, "quantity": 1},
                {"product_id": 2, "quantity": 16},
            ]
        }),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "insufficient_stock", "product_id": 2}
    assert read_database_state() == before


def test_missing_product_changes_nothing(order_test_client, stripe_checkout):
    before = read_database_state()

    response = order_test_client.post(
        "/checkout",
        headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({
            "items": [
                {"product_id": 1, "quantity": 1},
                {"product_id": 999, "quantity": 1},
            ]
        }),
    )

    assert response.status_code == 404
    assert read_database_state() == before