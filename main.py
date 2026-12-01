from datetime import datetime, timedelta, timezone
import os

import stripe
from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from uuid import UUID, uuid4

from fastapi import Header
from psycopg.types.json import Jsonb

from database import get_connection
from pydantic import BaseModel, Field, model_validator

app = FastAPI(title="CartFlow API")
CHECKOUT_CURRENCY = "sgd"
CHECKOUT_CREATION_WINDOW = timedelta(hours=1)

class OrderItemRequest(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1000)


class CreateOrderRequest(BaseModel):
    items: list[OrderItemRequest] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def check_unique_products(self):
        product_ids = [item.product_id for item in self.items]

        if len(product_ids) != len(set(product_ids)):
            raise ValueError("Each product must appear only once")

        return self


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/products")
def list_products():
    with get_connection() as connection:
        products = connection.execute(
            "SELECT id, name, price_cents, stock FROM products ORDER BY id"
        ).fetchall()

    return products


@app.get("/products/{product_id}")
def get_product(product_id: int):
    with get_connection() as connection:
        product = connection.execute(
            """
            SELECT id, name, price_cents, stock
            FROM products
            WHERE id = %s
            """,
            (product_id,),
        ).fetchone()

    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    return product


@app.get("/products/{product_id}/stock")
def get_stock(product_id: int):
    with get_connection() as connection:
        product = connection.execute(
            "SELECT id AS product_id, stock FROM products WHERE id = %s",
            (product_id,),
        ).fetchone()

    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    return product

@app.post("/orders", status_code=201)
def create_order(
    request: CreateOrderRequest,
    idempotency_key: UUID | None = Header(default=None),
):
    return _place_order(request, idempotency_key or uuid4(), status="placed")


def reserve_order(request: CreateOrderRequest, idempotency_key: UUID):
    return _place_order(request, idempotency_key, status="pending_payment")


def _place_order(request: CreateOrderRequest, key: UUID, *, status: str):
    # Sorting means differently ordered lists of the same items
    # are recognised as the same purchase.
    items = sorted(request.items, key=lambda item: item.product_id)
    payload = {
        "items": [item.model_dump() for item in items],
    }

    if status == "pending_payment":
        payload["initial_status"] = status

    with get_connection() as connection:
        claimed = connection.execute(
            """
            INSERT INTO checkout_requests
                (idempotency_key, request_payload)
            VALUES (%s, %s)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING idempotency_key
            """,
            (key, Jsonb(payload)),
        ).fetchone()

        if claimed is None:
            # A concurrent request using this key must finish
            # before the INSERT above resolves its conflict.
            previous = connection.execute(
                """
                SELECT request_payload, order_id
                FROM checkout_requests
                WHERE idempotency_key = %s
                """,
                (key,),
            ).fetchone()

            if previous["request_payload"] != payload:
                raise HTTPException(
                    status_code=409,
                    detail="This idempotency key was used for a different order",
                )

            order = connection.execute(
                """
                SELECT id, status, total_cents, created_at
                FROM orders
                WHERE id = %s
                """,
                (previous["order_id"],),
            ).fetchone()

            order_items = connection.execute(
                """
                SELECT product_id, quantity, unit_price_cents
                FROM order_items
                WHERE order_id = %s
                ORDER BY product_id
                """,
                (previous["order_id"],),
            ).fetchall()

        else:
            total_cents = 0
            order_items = []

            for item in items:
                product = connection.execute(
                    """
                    SELECT id, price_cents, stock
                    FROM products
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (item.product_id,),
                ).fetchone()

                if product is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Product {item.product_id} not found",
                    )

                if product["stock"] < item.quantity:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            f"Insufficient stock for product {item.product_id}"
                        ),
                    )

                total_cents += product["price_cents"] * item.quantity

                order_items.append({
                    "product_id": product["id"],
                    "quantity": item.quantity,
                    "unit_price_cents": product["price_cents"],
                })

            order = connection.execute(
                """
                INSERT INTO orders (total_cents, status)
                VALUES (%s, %s)
                RETURNING id, status, total_cents, created_at
                """,
                (total_cents, status),
            ).fetchone()

            for item in order_items:
                connection.execute(
                    """
                    INSERT INTO order_items
                        (order_id, product_id, quantity, unit_price_cents)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        order["id"],
                        item["product_id"],
                        item["quantity"],
                        item["unit_price_cents"],
                    ),
                )

                connection.execute(
                    """
                    UPDATE products
                    SET stock = stock - %s
                    WHERE id = %s
                    """,
                    (item["quantity"], item["product_id"]),
                )

            connection.execute(
                """
                UPDATE checkout_requests
                SET order_id = %s
                WHERE idempotency_key = %s
                """,
                (order["id"], key),
            )

    return {**order, "items": order_items}


def confirm_order_payment(order_id: int, *, amount_cents: int):
    """Apply a payment already verified by the provider integration."""
    with get_connection() as connection:
        order = _lock_order(connection, order_id)
        if amount_cents != order["total_cents"]:
            raise ValueError("Payment amount does not match order total")
        if order["status"] == "paid":
            return
        if order["status"] != "pending_payment":
            raise ValueError("Only pending orders can be paid")

        connection.execute(
            """
            UPDATE orders SET status = 'paid', paid_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (order_id,),
        )


def expire_order_reservation(order_id: int):
    """Release inventory after the provider confirms checkout has expired."""
    with get_connection() as connection:
        order = _lock_order(connection, order_id)
        if order["status"] != "pending_payment":
            return False

        items = connection.execute(
            """
            SELECT product_id, quantity FROM order_items
            WHERE order_id = %s ORDER BY product_id
            """,
            (order_id,),
        ).fetchall()
        for item in items:
            connection.execute(
                "UPDATE products SET stock = stock + %s WHERE id = %s",
                (item["quantity"], item["product_id"]),
            )

        connection.execute(
            "UPDATE orders SET status = 'expired' WHERE id = %s",
            (order_id,),
        )
        return True


def _lock_order(connection, order_id: int):
    order = connection.execute(
        "SELECT status, total_cents FROM orders WHERE id = %s FOR UPDATE",
        (order_id,),
    ).fetchone()
    if order is None:
        raise ValueError("Order not found")
    return order


def stripe_settings():
    key = os.getenv("STRIPE_SECRET_KEY", "")
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    origin = os.getenv("CHECKOUT_RETURN_ORIGIN", "").rstrip("/")
    if not key.startswith("sk_test_") or not secret or not origin:
        raise HTTPException(status_code=503, detail="Stripe test checkout is not configured")
    return key, secret, origin


@app.post("/checkout", status_code=201)
def start_checkout(request: CreateOrderRequest, idempotency_key: UUID = Header()):
    key, _, origin = stripe_settings()
    order = reserve_order(request, idempotency_key)

    # Serialize session creation per order. Stripe's idempotency key also
    # covers a lost API response or a failed local commit.
    with get_connection() as connection:
        checkout = connection.execute(
            """
            SELECT status, created_at, stripe_checkout_url FROM orders
            WHERE id = %s FOR UPDATE
            """,
            (order["id"],),
        ).fetchone()
        if checkout["status"] != "pending_payment":
            return {"order_id": order["id"], "status": checkout["status"], "checkout_url": None}
        if checkout["stripe_checkout_url"]:
            return {
                "order_id": order["id"],
                "status": checkout["status"],
                "checkout_url": checkout["stripe_checkout_url"],
            }
        if datetime.now(timezone.utc) - checkout["created_at"] >= CHECKOUT_CREATION_WINDOW:
            raise HTTPException(status_code=409, detail="This checkout needs reconciliation")

        client = stripe.StripeClient(key, http_client=stripe.RequestsClient(timeout=10))
        try:
            session = client.v1.checkout.sessions.create(
                {
                    "mode": "payment",
                    "allowed_payment_method_types": ["card"],
                    "adaptive_pricing": {"enabled": False},
                    "success_url": f"{origin}/?checkout_order={order['id']}",
                    "cancel_url": f"{origin}/?checkout_cancelled=1",
                    "metadata": {
                        "cartflow_order_id": str(order["id"]),
                        "cartflow_checkout_key": str(idempotency_key),
                    },
                    "line_items": [
                        {
                            "price_data": {
                                "currency": CHECKOUT_CURRENCY,
                                "product_data": {"name": f"Cartflow order #{order['id']}"},
                                "unit_amount": order["total_cents"],
                            },
                            "quantity": 1,
                        },
                    ],
                },
                options={"idempotency_key": f"cartflow-checkout-{idempotency_key}"},
            )
        except stripe.StripeError as error:
            raise HTTPException(
                status_code=502, detail="Stripe checkout could not start. Retry the same cart."
            ) from error

        connection.execute(
            """
            UPDATE orders SET stripe_session_id = %s, stripe_checkout_url = %s
            WHERE id = %s
            """,
            (session.id, session.url, order["id"]),
        )

    return {"order_id": order["id"], "status": "pending_payment", "checkout_url": session.url}


@app.post("/webhooks/stripe")
async def stripe_webhook(request: Request, stripe_signature: str = Header(default="")):
    _, secret, _ = stripe_settings()
    try:
        event = stripe.Webhook.construct_event(await request.body(), stripe_signature, secret)
    except (ValueError, stripe.SignatureVerificationError) as error:
        raise HTTPException(status_code=400, detail="Invalid Stripe webhook") from error

    await run_in_threadpool(apply_stripe_event, event)
    return {"received": True}


def apply_stripe_event(event):
    if event["livemode"] or event["type"] not in {
        "checkout.session.completed",
        "checkout.session.expired",
    }:
        return

    session = event["data"]["object"].to_dict()
    metadata = session.get("metadata") or {}
    if "cartflow_checkout_key" not in metadata:
        return

    try:
        key = UUID(metadata["cartflow_checkout_key"])
        order_id = int(metadata["cartflow_order_id"])
    except (KeyError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Invalid checkout metadata") from error

    with get_connection() as connection:
        order = connection.execute(
            """
            SELECT o.total_cents, o.stripe_session_id
            FROM checkout_requests AS c JOIN orders AS o ON o.id = c.order_id
            WHERE c.idempotency_key = %s AND o.id = %s
              AND c.request_payload->>'initial_status' = 'pending_payment'
            """,
            (key, order_id),
        ).fetchone()

    # The signed event can also identify a session whose creation response
    # was lost before its ID could be saved.
    if (
        order is None
        or order["stripe_session_id"] not in (None, session["id"])
        or session.get("currency") != CHECKOUT_CURRENCY
        or session.get("amount_total") != order["total_cents"]
    ):
        raise HTTPException(status_code=409, detail="Stripe session does not match the order")

    if event["type"] == "checkout.session.expired":
        expire_order_reservation(order_id)
    elif session.get("payment_status") == "paid" or (
        session.get("payment_status") == "no_payment_required" and order["total_cents"] == 0
    ):
        try:
            confirm_order_payment(order_id, amount_cents=session["amount_total"])
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/orders/{order_id}")
def get_order(order_id: int):
    with get_connection() as connection:
        order = connection.execute(
            """
            SELECT id, status, total_cents, created_at
            FROM orders
            WHERE id = %s
            """,
            (order_id,),
        ).fetchone()

        if order is None:
            raise HTTPException(
                status_code=404,
                detail="Order not found",
            )

        items = connection.execute(
            """
            SELECT product_id, quantity, unit_price_cents
            FROM order_items
            WHERE order_id = %s
            ORDER BY product_id
            """,
            (order_id,),
        ).fetchall()

    return {**order, "items": items}


@app.get("/analytics/summary")
def get_analytics_summary():
    with get_connection() as connection:
        # Keep all dashboard queries on the same database snapshot.
        connection.execute(
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        )

        totals = connection.execute(
            """
            SELECT
                COUNT(*) AS order_count,
                COALESCE(SUM(total_cents), 0) AS total_sales_cents
            FROM orders
            WHERE status IN ('placed', 'paid')
            """
        ).fetchone()

        units = connection.execute(
            """
            SELECT COALESCE(SUM(oi.quantity), 0) AS units_sold
            FROM order_items AS oi
            JOIN orders AS o ON o.id = oi.order_id
            WHERE o.status IN ('placed', 'paid')
            """
        ).fetchone()

        top_products = connection.execute(
            """
            SELECT
                p.id AS product_id,
                p.name,
                SUM(oi.quantity) AS units_sold,
                SUM(
                    oi.quantity::BIGINT * oi.unit_price_cents
                ) AS sales_cents
            FROM order_items AS oi
            JOIN orders AS o ON o.id = oi.order_id
            JOIN products AS p ON p.id = oi.product_id
            WHERE o.status IN ('placed', 'paid')
            GROUP BY p.id, p.name
            ORDER BY units_sold DESC, p.id
            LIMIT 5
            """
        ).fetchall()

        daily_sales = connection.execute(
            """
            WITH days AS (
                SELECT
                    (
                        CURRENT_TIMESTAMP
                        AT TIME ZONE 'Asia/Singapore'
                    )::DATE - offset_days AS sale_date
                FROM generate_series(0, 6) AS offsets(offset_days)
            ),
            daily_sales AS (
                SELECT
                    (
                        COALESCE(paid_at, created_at) AT TIME ZONE 'Asia/Singapore'
                    )::DATE AS sale_date,
                    COUNT(*) AS order_count,
                    SUM(total_cents) AS sales_cents
                FROM orders
                WHERE status IN ('placed', 'paid')
                  AND COALESCE(paid_at, created_at) >= (
                      (
                          (
                              CURRENT_TIMESTAMP
                              AT TIME ZONE 'Asia/Singapore'
                          )::DATE - 6
                      )::TIMESTAMP AT TIME ZONE 'Asia/Singapore'
                  )
                  AND COALESCE(paid_at, created_at) < (
                      (
                          (
                              CURRENT_TIMESTAMP
                              AT TIME ZONE 'Asia/Singapore'
                          )::DATE + 1
                      )::TIMESTAMP AT TIME ZONE 'Asia/Singapore'
                  )
                GROUP BY 1
            )
            SELECT
                d.sale_date,
                COALESCE(s.order_count, 0) AS order_count,
                COALESCE(s.sales_cents, 0) AS sales_cents
            FROM days AS d
            LEFT JOIN daily_sales AS s
                ON s.sale_date = d.sale_date
            ORDER BY d.sale_date
            """
        ).fetchall()

    return {
        "timezone": "Asia/Singapore",
        "totals": {
            **totals,
            "units_sold": units["units_sold"],
        },
        "top_products": top_products,
        "daily_sales": daily_sales,
    }