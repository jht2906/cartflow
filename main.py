from fastapi import FastAPI, HTTPException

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
def create_order(request: CreateOrderRequest):
    with get_connection() as connection:
        total_cents = 0
        order_items = []

        # Lock products in a consistent order to reduce deadlock risk.
        for item in sorted(request.items, key=lambda item: item.product_id):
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
                    detail=f"Insufficient stock for product {item.product_id}",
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