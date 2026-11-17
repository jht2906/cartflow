from fastapi import FastAPI, HTTPException

from database import get_connection

app = FastAPI(title="CartFlow API")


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