import os
import secrets
from types import SimpleNamespace

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

import main


@pytest.fixture(autouse=True)
def disable_checkout_worker(monkeypatch):
    monkeypatch.setenv("CHECKOUT_RECONCILE_INTERVAL_SECONDS", "0")


@pytest.fixture
def order_test_client(monkeypatch):
    def test_connection():
        return psycopg.connect(
            host=os.environ["DB_HOST"],
            port=os.environ["DB_PORT"],
            dbname="cartflow_test",
            user=os.environ["DB_USER"],
            password=os.environ["DB_PASSWORD"],
            row_factory=dict_row,
        )

    def reset_database():
        with test_connection() as connection:
            # Guard against accidentally clearing another database.
            database = connection.execute(
                "SELECT current_database() AS name"
            ).fetchone()

            if database["name"] != "cartflow_test":
                raise RuntimeError("Expected cartflow_test database")

            connection.execute(
                """
                TRUNCATE TABLE order_shipments, merchant_journal, merchant_payouts, refund_requests, order_refunds, checkout_requests, order_items, orders, products, customer_sessions, customers
                RESTART IDENTITY
                """
            )

            connection.execute(
                """
                INSERT INTO products (name, price_cents, stock)
                VALUES
                    ('Keyboard', 5900, 10),
                    ('Mouse', 2500, 15)
                """
            )

    # Replace the connection function used by main.py for this test.
    monkeypatch.setattr(main, "get_connection", test_connection)
    monkeypatch.setattr(main.merchant_ledger, "get_connection", test_connection)
    monkeypatch.setattr(main.customer_accounts, "get_connection", test_connection)

    reset_database()
    monkeypatch.setenv("MERCHANT_ACCESS_KEY", secrets.token_urlsafe(32))

    try:
        token = secrets.token_urlsafe(32)
        with test_connection() as connection:
            customer = connection.execute(
                "INSERT INTO customers (email, password_hash) VALUES ('fixture@example.com', 'fixture') RETURNING id"
            ).fetchone()
            connection.execute(
                """
                INSERT INTO customer_sessions (token_hash, customer_id, expires_at)
                VALUES (%s, %s, CURRENT_TIMESTAMP + INTERVAL '1 hour')
                """,
                (main.customer_accounts.token_digest(token), customer["id"]),
            )
        with TestClient(main.app) as client:
            client.cookies.set(main.customer_accounts.COOKIE, token)
            yield client
    finally:
        reset_database()

@pytest.fixture
def stripe_checkout(monkeypatch):
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_cartflow")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_cartflow_test")
    monkeypatch.setenv("CHECKOUT_RETURN_ORIGIN", "http://localhost:5173")
    calls = []

    def create(params, *, options):
        calls.append((params, options))
        return SimpleNamespace(id=f"cs_test_cartflow_{len(calls)}", url="https://checkout.stripe.com/test")

    sessions = SimpleNamespace(create=create)
    client = SimpleNamespace(v1=SimpleNamespace(checkout=SimpleNamespace(sessions=sessions)))
    monkeypatch.setattr(main.stripe, "StripeClient", lambda *args, **kwargs: client)
    return calls


def with_delivery(payload):
    return {
        **payload,
        "delivery_address": {
            "recipient": "Sample Customer",
            "line1": "1 Demo Street",
            "line2": "",
            "postal_code": "123456",
        },
    }
