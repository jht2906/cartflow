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


def test_successful_order(order_test_client):
    response = order_test_client.post(
        "/orders",
        json={
            "items": [
                {"product_id": 1, "quantity": 2},
                {"product_id": 2, "quantity": 1},
            ]
        },
    )

    assert response.status_code == 201

    order = response.json()
    assert order["total_cents"] == 14300

    # Check that the order can be retrieved from the database.
    saved_response = order_test_client.get(f"/orders/{order['id']}")

    assert saved_response.status_code == 200
    assert saved_response.json() == order

    assert read_database_state() == {
        "products": [
            {"id": 1, "stock": 8},
            {"id": 2, "stock": 14},
        ],
        "order_count": 1,
        "item_count": 2,
    }


def test_insufficient_stock_changes_nothing(order_test_client):
    before = read_database_state()

    response = order_test_client.post(
        "/orders",
        json={
            "items": [
                {"product_id": 1, "quantity": 1},
                {"product_id": 2, "quantity": 16},
            ]
        },
    )

    assert response.status_code == 409
    assert read_database_state() == before


def test_missing_product_changes_nothing(order_test_client):
    before = read_database_state()

    response = order_test_client.post(
        "/orders",
        json={
            "items": [
                {"product_id": 1, "quantity": 1},
                {"product_id": 999, "quantity": 1},
            ]
        },
    )

    assert response.status_code == 404
    assert read_database_state() == before