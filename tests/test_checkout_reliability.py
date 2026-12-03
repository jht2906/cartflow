from conftest import with_delivery

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient

import main


def order_payload(quantity=1):
    return {
        "items": [
            {"product_id": 1, "quantity": quantity},
        ]
    }


def set_keyboard_stock(stock):
    with main.get_connection() as connection:
        connection.execute(
            "UPDATE products SET stock = %s WHERE id = 1",
            (stock,),
        )


def database_state():
    with main.get_connection() as connection:
        stock = connection.execute(
            "SELECT stock FROM products WHERE id = 1"
        ).fetchone()["stock"]

        orders = connection.execute(
            "SELECT COUNT(*) AS count FROM orders"
        ).fetchone()["count"]

        items = connection.execute(
            """
            SELECT
                COUNT(*) AS count,
                COALESCE(SUM(quantity), 0) AS units
            FROM order_items
            """
        ).fetchone()

        checkout_requests = connection.execute(
            "SELECT COUNT(*) AS count FROM checkout_requests"
        ).fetchone()["count"]

    return {
        "stock": stock,
        "orders": orders,
        "items": items["count"],
        "units": items["units"],
        "checkout_requests": checkout_requests,
    }


def simultaneous_purchases(keys, token):
    barrier = Barrier(2)

    def purchase(key):
        with TestClient(main.app) as client:
            client.cookies.set(main.customer_accounts.COOKIE, token)
            barrier.wait(timeout=10)

            return client.post(
                "/checkout",
                headers={"Idempotency-Key": key},
                json=with_delivery(order_payload()),
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(purchase, key)
            for key in keys
        ]

        return [
            future.result(timeout=20)
            for future in futures
        ]


def test_competing_purchases_cannot_oversell(order_test_client, stripe_checkout):
    set_keyboard_stock(1)

    responses = simultaneous_purchases(
        [str(uuid4()), str(uuid4())], order_test_client.cookies.get(main.customer_accounts.COOKIE),
    )

    assert sorted(
        response.status_code for response in responses
    ) == [201, 409]

    assert database_state() == {
        "stock": 0,
        "orders": 1,
        "items": 1,
        "units": 1,
        "checkout_requests": 1,
    }


def test_simultaneous_retries_create_one_order(order_test_client, stripe_checkout):
    set_keyboard_stock(1)
    key = str(uuid4())

    responses = simultaneous_purchases([key, key], order_test_client.cookies.get(main.customer_accounts.COOKIE))

    assert [response.status_code for response in responses] == [201, 201]
    assert responses[0].json() == responses[1].json()

    assert database_state() == {
        "stock": 0,
        "orders": 1,
        "items": 1,
        "units": 1,
        "checkout_requests": 1,
    }


def test_same_key_with_different_items_is_rejected(order_test_client, stripe_checkout):
    headers = {"Idempotency-Key": str(uuid4())}

    first = order_test_client.post(
        "/checkout",
        headers=headers,
        json=with_delivery(order_payload(quantity=1)),
    )

    assert first.status_code == 201
    before = database_state()

    changed = order_test_client.post(
        "/checkout",
        headers=headers,
        json=with_delivery(order_payload(quantity=2)),
    )

    assert changed.status_code == 409
    assert database_state() == before


def test_failed_purchase_can_retry_after_restock(order_test_client, stripe_checkout):
    set_keyboard_stock(0)
    headers = {"Idempotency-Key": str(uuid4())}

    failed = order_test_client.post(
        "/checkout",
        headers=headers,
        json=with_delivery(order_payload()),
    )

    assert failed.status_code == 409

    assert database_state() == {
        "stock": 0,
        "orders": 0,
        "items": 0,
        "units": 0,
        "checkout_requests": 0,
    }

    set_keyboard_stock(1)

    retried = order_test_client.post(
        "/checkout",
        headers=headers,
        json=with_delivery(order_payload()),
    )

    assert retried.status_code == 201

    assert database_state() == {
        "stock": 0,
        "orders": 1,
        "items": 1,
        "units": 1,
        "checkout_requests": 1,
    }