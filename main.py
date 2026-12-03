from datetime import datetime, timedelta, timezone
import json
import os
from hashlib import sha256
from hmac import compare_digest
from typing import Annotated, Literal

import stripe
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from uuid import UUID, uuid4

from fastapi import Header
from psycopg.types.json import Jsonb

from database import get_connection
from checkout_worker import checkout_recovery_lifespan
import merchant_ledger
import customer_accounts
from pydantic import BaseModel, Field, StringConstraints, model_validator

app = FastAPI(title="CartFlow API", lifespan=checkout_recovery_lifespan)
CHECKOUT_CURRENCY = "sgd"
CHECKOUT_CREATION_WINDOW = timedelta(hours=1)
app.include_router(customer_accounts.router)

class RefundRequestInput(BaseModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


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


AddressText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class DeliveryAddress(BaseModel):
    recipient: AddressText
    line1: AddressText
    line2: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    postal_code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9]{6}$")]
    country: Literal["SG"] = "SG"


class CheckoutRequest(CreateOrderRequest):
    delivery_address: DeliveryAddress


class ShipmentInput(BaseModel):
    carrier: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    tracking_number: AddressText


# Used by account history, merchant queue and shipment eligibility.
FULFILMENT_CASE = """
    CASE
        WHEN sh.order_id IS NOT NULL THEN 'shipped'
        WHEN o.delivery_address IS NULL OR o.status NOT IN ('pending_payment', 'paid') THEN NULL
        WHEN o.status = 'pending_payment' THEN 'awaiting_payment'
        WHEN r.status = 'pending' OR f.status IN ('requested', 'pending', 'requires_action', 'succeeded')
            THEN 'on_hold'
        ELSE 'ready_to_ship'
    END
"""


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

def reserve_order(
    request: CreateOrderRequest, idempotency_key: UUID, *, customer_id: int | None = None,
    delivery_address: DeliveryAddress | None = None,
):
    # Sorting means differently ordered lists of the same items
    # are recognised as the same purchase.
    items = sorted(request.items, key=lambda item: item.product_id)
    payload = {
        "items": [item.model_dump() for item in items],
        "initial_status": "pending_payment",
    }
    if customer_id is not None:
        payload["customer_id"] = customer_id
    address = delivery_address.model_dump() if delivery_address else None
    if address:
        # Keep one copy of the delivery address, while binding checkout retries to it.
        payload["delivery_address_digest"] = sha256(json.dumps(address, sort_keys=True).encode()).hexdigest()

    with get_connection() as connection:
        claimed = connection.execute(
            """
            INSERT INTO checkout_requests
                (idempotency_key, request_payload)
            VALUES (%s, %s)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING idempotency_key
            """,
            (idempotency_key, Jsonb(payload)),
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
                (idempotency_key,),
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
                        detail={
                            "code": "insufficient_stock",
                            "product_id": item.product_id,
                        },
                    )

                total_cents += product["price_cents"] * item.quantity

                order_items.append({
                    "product_id": product["id"],
                    "quantity": item.quantity,
                    "unit_price_cents": product["price_cents"],
                })

            order = connection.execute(
                """
                INSERT INTO orders (total_cents, status, customer_id, delivery_address)
                VALUES (%s, 'pending_payment', %s, %s)
                RETURNING id, status, total_cents, created_at
                """,
                (total_cents, customer_id, Jsonb(address) if address else None),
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
                (order["id"], idempotency_key),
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
            UPDATE orders SET status = 'paid', paid_at = CURRENT_TIMESTAMP,
                checkout_review_reason = NULL
            WHERE id = %s
            """,
            (order_id,),
        )

        merchant_ledger.record_payment(connection, order_id, amount_cents)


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
            "UPDATE orders SET status = 'expired', checkout_review_reason = NULL WHERE id = %s",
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
def start_checkout(
    request: CheckoutRequest,
    idempotency_key: UUID = Header(),
    customer_id: int = Depends(customer_accounts.require_customer),
    checkout_customer_id: int | None = Header(default=None),
):
    if checkout_customer_id is not None and checkout_customer_id != customer_id:
        raise HTTPException(status_code=409, detail="Your signed-in account changed. Reload the cart before checking out.")
    key, _, origin = stripe_settings()
    order = reserve_order(
        request, idempotency_key, customer_id=customer_id, delivery_address=request.delivery_address,
    )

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
    if event["livemode"]:
        return

    if event["type"] in {"refund.created", "refund.updated", "refund.failed"}:
        apply_stripe_refund_event(event["data"]["object"].to_dict())
        return

    if event["type"] not in {"checkout.session.completed", "checkout.session.expired"}:
        return

    apply_stripe_session(
        event["data"]["object"].to_dict(),
        expired=event["type"] == "checkout.session.expired",
    )


def apply_stripe_session(session, *, expired: bool):
    """Apply a Checkout Session verified by the webhook or Stripe API."""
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

    if expired:
        expire_order_reservation(order_id)
        return "expired"
    elif session.get("payment_status") == "paid" or (
        session.get("payment_status") == "no_payment_required" and order["total_cents"] == 0
    ):
        try:
            confirm_order_payment(order_id, amount_cents=session["amount_total"])
            return "paid"
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error


@app.get("/orders/{order_id}")
def get_order(
    order_id: int, response: Response, order_access_key: UUID | None = Header(default=None),
    customer_id: int | None = Depends(customer_accounts.current_customer_id),
):
    response.headers["Cache-Control"] = "private, no-store"
    with get_connection() as connection:
        order = connection.execute(
            """
            SELECT o.id, o.status, o.total_cents, o.created_at, o.paid_at,
                   o.customer_id, o.stripe_checkout_url, o.delivery_address,
                   o.stripe_session_id IS NOT NULL AS has_stripe_session,
                   c.idempotency_key AS access_key
            FROM orders AS o
            LEFT JOIN checkout_requests AS c ON c.order_id = o.id
            WHERE o.id = %s
            """,
            (order_id,),
        ).fetchone()

        if order is None or not may_read_order(order, customer_id, order_access_key):
            raise HTTPException(status_code=404, detail="Order not found")

        items = fetch_order_items(connection, order_id)
        refund = get_order_refund(connection, order_id)
        refund_request = get_refund_request(connection, order_id)
        fulfilment = get_fulfilment(connection, order_id)

    owned = order.pop("customer_id") is not None
    has_access_key = order.pop("access_key") is not None
    has_stripe_session = order.pop("has_stripe_session")
    checkout_url = order.pop("stripe_checkout_url")
    return {
        **order,
        "items": items,
        "refund": refund,
        "refund_request": refund_request,
        **fulfilment,
        "can_request_refund": (
            (owned or has_access_key) and has_stripe_session and order["status"] == "paid"
            and order["total_cents"] > 0 and refund is None and refund_request is None
        ),
        "currency": CHECKOUT_CURRENCY.upper(),
        "checkout_url": checkout_url if order["status"] == "pending_payment" else None,
    }


def may_read_order(order, customer_id, order_access_key):
    if order["customer_id"] is not None:
        return order["customer_id"] == customer_id
    return order["access_key"] is not None and order["access_key"] == order_access_key


@app.get("/account/orders")
def list_account_orders(
    response: Response,
    customer_id: int = Depends(customer_accounts.require_customer),
    before_id: int | None = Query(default=None, gt=0),
):
    response.headers["Cache-Control"] = "private, no-store"
    page_size = 25
    with get_connection() as connection:
        orders = connection.execute(
            f"""
            SELECT o.id, o.status, o.total_cents, o.created_at,
                   {FULFILMENT_CASE} AS fulfilment_status,
                   CASE WHEN f.order_id IS NOT NULL THEN jsonb_build_object('status', f.status) END AS refund,
                   CASE WHEN r.order_id IS NOT NULL THEN jsonb_build_object('status', r.status) END AS refund_request,
                   COALESCE(items.data, '[]'::JSONB) AS items
            FROM orders AS o
            LEFT JOIN order_refunds AS f ON f.order_id = o.id
            LEFT JOIN refund_requests AS r ON r.order_id = o.id
            LEFT JOIN order_shipments AS sh ON sh.order_id = o.id
            LEFT JOIN LATERAL (
                SELECT jsonb_agg(jsonb_build_object('name', p.name, 'quantity', i.quantity)
                                 ORDER BY i.product_id) AS data
                FROM order_items AS i JOIN products AS p ON p.id = i.product_id
                WHERE i.order_id = o.id
            ) AS items ON TRUE
            WHERE o.customer_id = %s AND (%s::BIGINT IS NULL OR o.id < %s)
            ORDER BY o.id DESC LIMIT %s
            """,
            (customer_id, before_id, before_id, page_size + 1),
        ).fetchall()
    return {
        "orders": [{**order, "currency": CHECKOUT_CURRENCY.upper()} for order in orders[:page_size]],
        "next_before_id": orders[page_size - 1]["id"] if len(orders) > page_size else None,
    }


def get_refund_request(connection, order_id: int):
    return connection.execute(
        """
        SELECT reason, status, created_at, reviewed_at
        FROM refund_requests WHERE order_id = %s
        """,
        (order_id,),
    ).fetchone()


@app.post("/orders/{order_id}/refund-request")
def request_order_refund(
    order_id: int, body: RefundRequestInput, response: Response,
    order_access_key: UUID | None = Header(default=None),
    customer_id: int | None = Depends(customer_accounts.current_customer_id),
):
    response.headers["Cache-Control"] = "private, no-store"
    with get_connection() as connection:
        order = connection.execute(
            """
            SELECT o.status, o.total_cents, o.stripe_session_id, o.customer_id,
                   c.idempotency_key AS access_key
            FROM orders AS o LEFT JOIN checkout_requests AS c ON c.order_id = o.id
                AND c.request_payload->>'initial_status' = 'pending_payment'
            WHERE o.id = %s
            FOR UPDATE OF o
            """,
            (order_id,),
        ).fetchone()
        if order is None or not may_read_order(order, customer_id, order_access_key):
            raise HTTPException(status_code=404, detail="Order not found")
        existing = get_refund_request(connection, order_id)
        if existing:
            if existing["reason"] != body.reason:
                raise HTTPException(status_code=409, detail="This order already has a refund request")
            return existing
        if (
            order["status"] != "paid" or not order["stripe_session_id"]
            or order["total_cents"] <= 0 or get_order_refund(connection, order_id) is not None
        ):
            raise HTTPException(status_code=409, detail="This order is not eligible for a refund request")

        return connection.execute(
            """
            INSERT INTO refund_requests (order_id, reason) VALUES (%s, %s)
            RETURNING reason, status, created_at, reviewed_at
            """,
            (order_id, body.reason),
        ).fetchone()


def fetch_order_items(connection, order_id: int):
    return connection.execute(
        """
        SELECT oi.product_id, p.name, oi.quantity, oi.unit_price_cents
        FROM order_items AS oi
        JOIN products AS p ON p.id = oi.product_id
        WHERE oi.order_id = %s
        ORDER BY oi.product_id
        """,
        (order_id,),
    ).fetchall()


def require_merchant(response: Response, merchant_access_key: str = Header(default="")):
    expected = os.getenv("MERCHANT_ACCESS_KEY", "")
    if len(expected) < 32:
        raise HTTPException(status_code=503, detail="Merchant access is not configured")
    if not compare_digest(expected.encode(), merchant_access_key.encode()):
        raise HTTPException(status_code=401, detail="Invalid merchant access key")
    response.headers["Cache-Control"] = "private, no-store"


app.include_router(merchant_ledger.router, dependencies=[Depends(require_merchant)])


@app.get("/merchant/orders", dependencies=[Depends(require_merchant)])
def list_merchant_orders(
    status: Literal["pending_payment", "paid", "expired", "placed"] | None = None,
    before_id: int | None = Query(default=None, gt=0),
    refund_review: bool = False,
    ready_to_ship: bool = False,
):
    page_size = 25
    cutoff = datetime.now(timezone.utc) - CHECKOUT_CREATION_WINDOW
    with get_connection() as connection:
        orders = connection.execute(
            f"""
            SELECT o.id, o.status, o.total_cents, o.created_at, o.paid_at,
                   {FULFILMENT_CASE} AS fulfilment_status,
                   (o.status = 'pending_payment' AND o.created_at <= %s) AS needs_attention,
                   r.status AS refund_request_status, f.status AS refund_status,
                   o.checkout_review_reason
            FROM orders AS o
            LEFT JOIN refund_requests AS r ON r.order_id = o.id
            LEFT JOIN order_refunds AS f ON f.order_id = o.id
            LEFT JOIN order_shipments AS sh ON sh.order_id = o.id
            WHERE (%s::TEXT IS NULL OR o.status = %s)
              AND (%s::BIGINT IS NULL OR o.id < %s)
              AND (NOT %s OR r.status = 'pending')
              AND (NOT %s OR ({FULFILMENT_CASE}) = 'ready_to_ship')
            ORDER BY o.id DESC
            LIMIT %s
            """,
            (cutoff, status, status, before_id, before_id, refund_review, ready_to_ship, page_size + 1),
        ).fetchall()
    return {
        "orders": orders[:page_size],
        "currency": CHECKOUT_CURRENCY.upper(),
        "next_before_id": orders[page_size - 1]["id"] if len(orders) > page_size else None,
    }


@app.get("/merchant/orders/{order_id}", dependencies=[Depends(require_merchant)])
def get_merchant_order(order_id: int):
    with get_connection() as connection:
        order = connection.execute(
            """
            SELECT id, status, total_cents, created_at, paid_at, stripe_session_id, checkout_review_reason, delivery_address
            FROM orders WHERE id = %s
            """,
            (order_id,),
        ).fetchone()
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        items = fetch_order_items(connection, order_id)
        refund = get_order_refund(connection, order_id)
        refund_request = get_refund_request(connection, order_id)
        fulfilment = get_fulfilment(connection, order_id)
    return {
        **order, "currency": CHECKOUT_CURRENCY.upper(), "items": items,
        "refund": refund, "refund_request": refund_request, **fulfilment,
    }


def get_fulfilment(connection, order_id: int):
    row = connection.execute(
        f"""
        SELECT {FULFILMENT_CASE} AS fulfilment_status, sh.carrier, sh.tracking_number, sh.shipped_at
        FROM orders AS o
        LEFT JOIN order_shipments AS sh ON sh.order_id = o.id
        LEFT JOIN refund_requests AS r ON r.order_id = o.id
        LEFT JOIN order_refunds AS f ON f.order_id = o.id
        WHERE o.id = %s
        """,
        (order_id,),
    ).fetchone()
    status = row.pop("fulfilment_status")
    return {"fulfilment_status": status, "shipment": row if status == "shipped" else None}


@app.post("/merchant/orders/{order_id}/shipment", dependencies=[Depends(require_merchant)])
def ship_order(order_id: int, body: ShipmentInput):
    with get_connection() as connection:
        order = connection.execute(
            "SELECT id FROM orders WHERE id = %s FOR UPDATE", (order_id,),
        ).fetchone()
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        fulfilment = get_fulfilment(connection, order_id)
        existing = fulfilment["shipment"]
        if existing:
            if any(existing[field] != value for field, value in body.model_dump().items()):
                raise HTTPException(status_code=409, detail="This order already has different shipment details")
            return existing
        if fulfilment["fulfilment_status"] != "ready_to_ship":
            raise HTTPException(status_code=409, detail="This order is not ready to ship")
        return connection.execute(
            """
            INSERT INTO order_shipments (order_id, carrier, tracking_number)
            VALUES (%s, %s, %s)
            RETURNING carrier, tracking_number, shipped_at
            """,
            (order_id, body.carrier, body.tracking_number),
        ).fetchone()


@app.post("/merchant/orders/{order_id}/refund-request/decline", dependencies=[Depends(require_merchant)])
def decline_refund_request(order_id: int):
    with get_connection() as connection:
        connection.execute("SELECT id FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
        request = get_refund_request(connection, order_id)
        if request is None:
            raise HTTPException(status_code=404, detail="Refund request not found")
        if request["status"] == "declined":
            return request
        if request["status"] != "pending":
            raise HTTPException(status_code=409, detail="Refund request has already been approved")

        return connection.execute(
            """
            UPDATE refund_requests SET status = 'declined', reviewed_at = CURRENT_TIMESTAMP
            WHERE order_id = %s
            RETURNING reason, status, created_at, reviewed_at
            """,
            (order_id,),
        ).fetchone()


def get_order_refund(connection, order_id: int):
    return connection.execute(
        """
        SELECT amount_cents, status, updated_at
        FROM order_refunds WHERE order_id = %s
        """,
        (order_id,),
    ).fetchone()


@app.post("/merchant/orders/{order_id}/refund", dependencies=[Depends(require_merchant)])
def refund_merchant_order(order_id: int):
    key, _, _ = stripe_settings()
    client = stripe.StripeClient(key, http_client=stripe.RequestsClient(timeout=10))

    # Commit the request key before the provider call so a lost response can
    # be retried using the same Stripe idempotency key.
    with get_connection() as connection:
        order = connection.execute(
            """
            SELECT status, total_cents, stripe_session_id
            FROM orders WHERE id = %s FOR UPDATE
            """,
            (order_id,),
        ).fetchone()
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        if order["status"] != "paid" or not order["stripe_session_id"] or order["total_cents"] <= 0:
            raise HTTPException(status_code=409, detail="Only paid Stripe orders can be refunded")

        refund_request = get_refund_request(connection, order_id)
        if refund_request and refund_request["status"] == "declined":
            raise HTTPException(status_code=409, detail="The customer refund request was declined")

        if get_order_refund(connection, order_id) is None:
            try:
                session = client.v1.checkout.sessions.retrieve(order["stripe_session_id"]).to_dict()
            except stripe.StripeError as error:
                raise HTTPException(status_code=502, detail="Could not verify the Stripe payment") from error
            intent = session.get("payment_intent")
            if (
                session.get("id") != order["stripe_session_id"]
                or session.get("livemode") is not False
                or session.get("payment_status") != "paid"
                or session.get("amount_total") != order["total_cents"]
                or session.get("currency") != CHECKOUT_CURRENCY
                or not isinstance(intent, str)
                or not intent.startswith("pi_")
            ):
                raise HTTPException(status_code=409, detail="Stripe payment does not match this order")

            connection.execute(
                """
                INSERT INTO order_refunds (order_id, request_key, payment_intent_id, amount_cents)
                VALUES (%s, %s, %s, %s)
                """,
                (order_id, uuid4(), intent, order["total_cents"]),
            )

        if refund_request and refund_request["status"] == "pending":
            connection.execute(
                """
                UPDATE refund_requests SET status = 'approved', reviewed_at = CURRENT_TIMESTAMP
                WHERE order_id = %s
                """,
                (order_id,),
            )

    return submit_or_refresh_refund(client.v1.refunds, order_id)


def submit_or_refresh_refund(refunds, order_id: int):
    with get_connection() as connection:
        request = connection.execute(
            "SELECT * FROM order_refunds WHERE order_id = %s FOR UPDATE", (order_id,),
        ).fetchone()
        if request["status"] in {"succeeded", "failed", "canceled"}:
            return get_order_refund(connection, order_id)

        refund_id = request["stripe_refund_id"]
        try:
            if refund_id:
                refund = refunds.retrieve(refund_id).to_dict()
            else:
                if datetime.now(timezone.utc) - request["created_at"] >= CHECKOUT_CREATION_WINDOW:
                    raise HTTPException(status_code=409, detail="Refund requires reconciliation in Stripe")
                refund = refunds.create(
                    {
                        "payment_intent": request["payment_intent_id"],
                        "amount": request["amount_cents"],
                        "metadata": {"cartflow_refund_key": str(request["request_key"])},
                    },
                    options={"idempotency_key": f"cartflow-refund-{request['request_key']}"},
                ).to_dict()
        except stripe.StripeError as error:
            raise HTTPException(status_code=502, detail="Refund status is uncertain. Try again to check Stripe.") from error

        save_stripe_refund(connection, request, refund, expected_id=refund_id)
        return get_order_refund(connection, order_id)


def apply_stripe_refund_event(event_refund):
    metadata = event_refund.get("metadata") or {}
    try:
        request_key = UUID(metadata.get("cartflow_refund_key", ""))
    except (TypeError, ValueError):
        return

    with get_connection() as connection:
        request = connection.execute(
            "SELECT * FROM order_refunds WHERE request_key = %s FOR UPDATE",
            (request_key,),
        ).fetchone()
        if request is None:
            return
        refund_id = event_refund.get("id")
        if not refund_id or request["stripe_refund_id"] not in (None, refund_id):
            raise HTTPException(status_code=409, detail="Stripe refund does not match this order")

        # Stripe can deliver events out of order. Read current state while
        # holding the same lock used by merchant requests and other events.
        key, _, _ = stripe_settings()
        client = stripe.StripeClient(key, http_client=stripe.RequestsClient(timeout=10))
        try:
            refund = client.v1.refunds.retrieve(refund_id).to_dict()
        except stripe.StripeError as error:
            raise HTTPException(status_code=502, detail="Could not read Stripe refund") from error
        save_stripe_refund(connection, request, refund, expected_id=refund_id)


def save_stripe_refund(connection, request, refund, *, expected_id):
    status = refund.get("status")
    refund_id = refund.get("id")
    if (
        not refund_id
        or (expected_id is not None and refund_id != expected_id)
        or refund.get("amount") != request["amount_cents"]
        or refund.get("currency") != CHECKOUT_CURRENCY
        or refund.get("payment_intent") != request["payment_intent_id"]
        or (refund.get("metadata") or {}).get("cartflow_refund_key") != str(request["request_key"])
        or status not in {"pending", "requires_action", "succeeded", "failed", "canceled"}
    ):
        raise HTTPException(status_code=409, detail="Stripe refund does not match this order")

    if refund_id == request["stripe_refund_id"] and status == request["status"]:
        return

    merchant_ledger.record_refund_change(
        connection, request["order_id"], request["amount_cents"], request["status"], status,
    )
    connection.execute(
        """
        UPDATE order_refunds
        SET stripe_refund_id = %s, status = %s, updated_at = CURRENT_TIMESTAMP
        WHERE order_id = %s
        """,
        (refund_id, status, request["order_id"]),
    )


@app.get("/analytics/summary", dependencies=[Depends(require_merchant)])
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

        refunds = connection.execute(
            """
            SELECT COALESCE(SUM(amount_cents), 0) AS refunded_cents
            FROM order_refunds WHERE status = 'succeeded'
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
        "refunds": {
            **refunds,
            "net_sales_cents": totals["total_sales_cents"] - refunds["refunded_cents"],
        },
        "top_products": top_products,
        "daily_sales": daily_sales,
    }