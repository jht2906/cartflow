import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

import main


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
                TRUNCATE TABLE checkout_requests, order_items, orders, products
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

    reset_database()

    try:
        with TestClient(main.app) as client:
            yield client
    finally:
        reset_database()