import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient

import main


def fund_merchant():
    order = main.reserve_order(
        main.CreateOrderRequest(items=[{"product_id": 1, "quantity": 2}]), uuid4(),
    )
    main.confirm_order_payment(order["id"], amount_cents=11800)
    main.confirm_order_payment(order["id"], amount_cents=11800)
    return order["id"]


def test_paid_order_posts_balanced_entries_and_payout_is_repeatable(order_test_client):
    client = order_test_client
    headers = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    order_id = fund_merchant()
    assert client.get("/merchant/ledger").status_code == 401
    summary = client.get("/merchant/ledger", headers=headers).json()
    assert summary["available_cents"] == 11446
    assert [(entry["kind"], entry["amount_cents"], entry["order_id"]) for entry in summary["entries"]] == [
        ("fee", 354, order_id), ("payment", 11800, order_id),
    ]
    assert all(entry["debit_account"] != entry["credit_account"] for entry in summary["entries"])

    payload = {"amount_cents": 10000, "request_key": str(uuid4())}
    reserved = client.post("/merchant/payouts", headers=headers, json=payload)
    assert reserved.status_code == 201
    assert client.post("/merchant/payouts", headers=headers, json=payload).json() == reserved.json()
    assert client.post(
        "/merchant/payouts", headers=headers, json={**payload, "amount_cents": 100},
    ).status_code == 409
    summary = client.get("/merchant/ledger", headers=headers).json()
    assert (summary["available_cents"], summary["reserved_cents"]) == (1446, 10000)

    path = f"/merchant/payouts/{reserved.json()['id']}/resolve"
    failed = client.post(path, headers=headers, json={"status": "failed"})
    assert failed.json()["status"] == "failed"
    assert client.post(path, headers=headers, json={"status": "failed"}).json() == failed.json()
    assert client.post(path, headers=headers, json={"status": "settled"}).status_code == 409
    summary = client.get("/merchant/ledger", headers=headers).json()
    assert (summary["available_cents"], summary["reserved_cents"]) == (11446, 0)

    new = client.post(
        "/merchant/payouts", headers=headers,
        json={"amount_cents": 11000, "request_key": str(uuid4())},
    ).json()
    assert client.post(
        f"/merchant/payouts/{new['id']}/resolve", headers=headers, json={"status": "settled"},
    ).json()["status"] == "settled"
    summary = client.get("/merchant/ledger", headers=headers).json()
    assert (summary["available_cents"], summary["reserved_cents"], summary["settled_cents"]) == (446, 0, 11000)


def test_concurrent_payouts_cannot_reserve_the_same_funds(order_test_client):
    fund_merchant()
    headers = {"Merchant-Access-Key": os.environ["MERCHANT_ACCESS_KEY"]}
    barrier = Barrier(2)

    def reserve():
        with TestClient(main.app) as client:
            barrier.wait(timeout=5)
            return client.post(
                "/merchant/payouts", headers=headers,
                json={"amount_cents": 10000, "request_key": str(uuid4())},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(reserve) for _ in range(2)]
        assert sorted(request.result(timeout=10) for request in requests) == [201, 409]
    summary = order_test_client.get("/merchant/ledger", headers=headers).json()
    assert summary["reserved_cents"] == 10000
    assert len(summary["payouts"]) == 1
