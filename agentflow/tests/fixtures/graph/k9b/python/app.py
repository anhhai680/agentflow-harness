from fastapi import FastAPI

from service import OrderService

app = FastAPI()


@app.post("/orders")
def create_order(item: str):
    return OrderService.place(item)


@app.get("/orders/{order_id}")
def get_order(order_id: int):
    return OrderService.fetch(order_id)
