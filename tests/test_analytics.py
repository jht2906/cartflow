from conftest import with_delivery

import os
from uuid import uuid4

import main
def test_empty_dashboard(order_test_client):
    response = order_test_client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]})

    assert response.status_code == 200
    summary = response.json()

    assert summary["totals"] == {
        "order_count": 0,
        "total_sales_cents": 0,
        "units_sold": 0,
    }
    assert summary["top_products"] == []

    days = summary["daily_sales"]

    assert len(days) == 7
    assert len({day["sale_date"] for day in days}) == 7
    assert [day["sale_date"] for day in days] == sorted(
        day["sale_date"] for day in days
    )
    assert all(day["order_count"] == 0 for day in days)
    assert all(day["sales_cents"] == 0 for day in days)


def test_product_price_changes_do_not_change_past_sales(order_test_client, stripe_checkout):
    response = order_test_client.post(
        "/checkout",
        headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({
            "items": [
                {"product_id": 1, "quantity": 1},
            ]
        }),
    )
    assert response.status_code == 201
    main.confirm_order_payment(response.json()["order_id"], amount_cents=5900)

    with main.get_connection() as connection:
        connection.execute(
            "UPDATE products SET price_cents = %s WHERE id = %s",
            (9900, 1),
        )

    response = order_test_client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]})

    assert response.status_code == 200
    summary = response.json()

    assert summary["totals"]["total_sales_cents"] == 5900
    assert summary["top_products"][0]["sales_cents"] == 5900


def test_dashboard_counts_orders_and_items_correctly(order_test_client, stripe_checkout):
    # First order: two keyboards and one mouse = 14300 cents.
    first = order_test_client.post(
        "/checkout",
        headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({
            "items": [
                {"product_id": 1, "quantity": 2},
                {"product_id": 2, "quantity": 1},
            ]
        }),
    )
    assert first.status_code == 201
    main.confirm_order_payment(first.json()["order_id"], amount_cents=14300)

    # Second order: one mouse = 2500 cents.
    second = order_test_client.post(
        "/checkout",
        headers={"Idempotency-Key": str(uuid4())},
        json=with_delivery({
            "items": [
                {"product_id": 2, "quantity": 1},
            ]
        }),
    )
    assert second.status_code == 201
    main.confirm_order_payment(second.json()["order_id"], amount_cents=2500)

    response = order_test_client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]})

    assert response.status_code == 200
    summary = response.json()

    assert summary["totals"] == {
        "order_count": 2,
        "total_sales_cents": 16800,
        "units_sold": 4,
    }

    assert summary["top_products"] == [
        {
            "product_id": 1,
            "name": "Keyboard",
            "units_sold": 2,
            "sales_cents": 11800,
        },
        {
            "product_id": 2,
            "name": "Mouse",
            "units_sold": 2,
            "sales_cents": 5000,
        },
    ]

    # Both new orders fall within the dashboard's seven-day window.
    assert sum(
        day["order_count"] for day in summary["daily_sales"]
    ) == 2

    assert sum(
        day["sales_cents"] for day in summary["daily_sales"]
    ) == 16800


def test_legacy_order_remains_readable_and_counted(order_test_client):
    with main.get_connection() as connection:
        order = connection.execute(
            "INSERT INTO orders (status, total_cents) VALUES ('placed', 5900) RETURNING id"
        ).fetchone()

    assert order_test_client.get(f"/orders/{order['id']}").status_code == 404
    saved = order_test_client.get(
        f"/merchant/orders/{order['id']}",
        headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]},
    )
    assert saved.status_code == 200
    assert saved.json()["status"] == "placed"
    assert order_test_client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}).json()["totals"]["order_count"] == 1
