from fastapi import FastAPI, HTTPException

app = FastAPI(title = "CartFlow API")

products = [
    {"id": 1, "name": "Keyboard", "price_cents": 5900, "stock":10},
    {"id": 2, "name": "Mouse", "price_cents": 2500, "stock":15}
]

@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/products")
def list_products():
    return products

@app.get("/products/{product_id}")
def get_product(product_id: int):
    for product in products:
        if product["id"] == product_id:
            return product

    raise HTTPException(status_code = 404, detail="Product not found")

@app.get("/products/{product_id}/stock")
def get_stock(product_id: int):
    for product in products:
        if product["id"] == product_id:
            return {
                "product_id" : product["id"],
                "stock" : product["stock"],
            }
    raise HTTPException(status_code=404, detail="Product not found")