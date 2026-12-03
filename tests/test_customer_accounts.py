from conftest import with_delivery

from uuid import uuid4

from fastapi.testclient import TestClient

import main


PAYLOAD = {"items": [{"product_id": 1, "quantity": 1}]}
PASSWORD = "example-long-password"


def signup(client, email):
    response = client.post("/account/register", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "password_hash" not in response.json()
    return response.json()


def test_new_checkout_requires_account_and_enforces_order_ownership(order_test_client, stripe_checkout):
    key = str(uuid4())
    headers = {"Idempotency-Key": key}
    with TestClient(main.app) as owner, TestClient(main.app) as other:
        assert owner.post("/checkout", headers=headers, json=with_delivery(PAYLOAD)).status_code == 401
        assert owner.get("/account/orders").status_code == 401
        assert stripe_checkout == []
        account = signup(owner, "owner@example.com")
        signup(other, "other@example.com")
        checkout = owner.post("/checkout", headers=headers, json=with_delivery(PAYLOAD))
        assert checkout.status_code == 201
        order_id = checkout.json()["order_id"]
        path = f"/orders/{order_id}"
        main.confirm_order_payment(order_id, amount_cents=5900)

        assert owner.get(path).json()["can_request_refund"]
        assert [order["id"] for order in owner.get("/account/orders").json()["orders"]] == [order_id]
        assert other.get("/account/orders").json()["orders"] == []
        assert other.post("/checkout", headers=headers, json=with_delivery(PAYLOAD)).status_code == 409
        assert other.post(
            "/checkout",
            headers={"Idempotency-Key": str(uuid4()), "Checkout-Customer-Id": str(account["id"])},
            json=with_delivery(PAYLOAD),
        ).status_code == 409
        assert other.get(path, headers={"Order-Access-Key": key}).status_code == 404
        assert other.post(
            f"{path}/refund-request", headers={"Order-Access-Key": key}, json={"reason": "test"},
        ).status_code == 404
        assert owner.post(f"{path}/refund-request", json={"reason": "test"}).status_code == 200

        token = owner.cookies.get(main.customer_accounts.COOKIE)
        assert owner.post("/account/logout").status_code == 204
        assert owner.get("/account/session").json() is None
        assert owner.get(path, headers={"Order-Access-Key": key}).status_code == 404
        owner.cookies.set(main.customer_accounts.COOKIE, token)
        assert owner.get("/account/session").json() is None

        with TestClient(main.app) as second_device:
            failed = second_device.post("/account/login", json={
                "email": "owner@example.com", "password": "incorrect-password",
            })
            assert failed.status_code == 401
            login = second_device.post("/account/login", json={
                "email": "OWNER@example.com", "password": PASSWORD,
            })
            assert login.json() == account
            assert second_device.get(path).status_code == 200


def test_existing_guest_order_keeps_receipt_access(order_test_client):
    key = uuid4()
    order = main.reserve_order(main.CreateOrderRequest(**PAYLOAD), key)
    order_id = order["id"]
    with main.get_connection() as connection:
        connection.execute(
            "UPDATE orders SET stripe_session_id = 'cs_test_legacy' WHERE id = %s",
            (order_id,),
        )
    main.confirm_order_payment(order_id, amount_cents=5900)
    path = f"/orders/{order_id}"
    with TestClient(main.app) as guest:
        assert guest.get(path).status_code == 404
        headers = {"Order-Access-Key": str(key)}
        assert guest.get(path, headers=headers).status_code == 200
        assert guest.post(f"{path}/refund-request", headers=headers, json={"reason": "Earlier purchase"}).status_code == 200
