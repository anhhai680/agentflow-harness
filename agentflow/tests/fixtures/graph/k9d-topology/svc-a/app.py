from fastapi import FastAPI

app = FastAPI()


@app.get("/v2/orders/{id}")
def get_order(id: int):
    return {"id": id}
