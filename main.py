from fastapi import FastAPI, HTTPException
from uuid import UUID, uuid4

from fastapi import Header
from psycopg.types.json import Jsonb

from database import get_connection
from pydantic import BaseModel, Field, model_validator

app = FastAPI(title="CartFlow API")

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
    key = idempotency_key or uuid4()

    # Sorting means differently ordered lists of the same items
    # are recognised as the same purchase.
    items = sorted(request.items, key=lambda item: item.product_id)
    payload = {
        "items": [item.model_dump() for item in items],
    }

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
                INSERT INTO orders (total_cents)
                VALUES (%s)
                RETURNING id, status, total_cents, created_at
                """,
                (total_cents,),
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
            WHERE status = 'placed'
            """
        ).fetchone()

        units = connection.execute(
            """
            SELECT COALESCE(SUM(oi.quantity), 0) AS units_sold
            FROM order_items AS oi
            JOIN orders AS o ON o.id = oi.order_id
            WHERE o.status = 'placed'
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
            WHERE o.status = 'placed'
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
                        created_at AT TIME ZONE 'Asia/Singapore'
                    )::DATE AS sale_date,
                    COUNT(*) AS order_count,
                    SUM(total_cents) AS sales_cents
                FROM orders
                WHERE status = 'placed'
                  AND created_at >= (
                      (
                          (
                              CURRENT_TIMESTAMP
                              AT TIME ZONE 'Asia/Singapore'
                          )::DATE - 6
                      )::TIMESTAMP AT TIME ZONE 'Asia/Singapore'
                  )
                  AND created_at < (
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