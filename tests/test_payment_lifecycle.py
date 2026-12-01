import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

import main


def reserve_keyboard(key):
    return main.reserve_order(
        main.CreateOrderRequest(items=[{"product_id": 1, "quantity": 2}]),
        key,
    )


def test_reservation_counts_as_sale_only_after_payment(order_test_client):
    client = order_test_client
    key = uuid4()
    order = reserve_keyboard(key)
    order_id = order["id"]

    assert order["status"] == "pending_payment"
    assert reserve_keyboard(key) == order
    assert client.get("/products/1/stock").json()["stock"] == 8
    assert client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}).json()["totals"]["order_count"] == 0

    with pytest.raises(ValueError, match="amount"):
        main.confirm_order_payment(order_id, amount_cents=1)
    assert client.get(f"/orders/{order_id}", headers={"Order-Access-Key": str(key)}).json()["status"] == "pending_payment"

    main.confirm_order_payment(order_id, amount_cents=11800)
    main.confirm_order_payment(order_id, amount_cents=11800)
    assert main.expire_order_reservation(order_id) is False
    assert client.get(f"/orders/{order_id}", headers={"Order-Access-Key": str(key)}).json()["status"] == "paid"
    assert client.get("/products/1/stock").json()["stock"] == 8
    analytics = client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}).json()
    assert analytics["totals"] == {
        "order_count": 1,
        "total_sales_cents": 11800,
        "units_sold": 2,
    }
    assert analytics["daily_sales"][-1]["sales_cents"] == 11800


def test_expiry_restores_stock_once(order_test_client):
    client = order_test_client
    key = uuid4()
    order_id = reserve_keyboard(key)["id"]
    barrier = Barrier(2)

    def expire():
        barrier.wait(timeout=10)
        return main.expire_order_reservation(order_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(expire)
        second = executor.submit(expire)
        assert sorted([first.result(timeout=20), second.result(timeout=20)]) == [
            False,
            True,
        ]

    assert reserve_keyboard(key)["status"] == "expired"
    assert client.get("/products/1/stock").json()["stock"] == 10
    assert client.get("/analytics/summary", headers={"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}).json()["totals"]["order_count"] == 0
    with pytest.raises(ValueError, match="pending"):
        main.confirm_order_payment(order_id, amount_cents=11800)
