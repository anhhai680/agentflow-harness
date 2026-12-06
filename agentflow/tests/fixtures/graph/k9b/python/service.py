class OrderService:
    @staticmethod
    def place(item: str) -> dict:
        return {"item": item}

    @staticmethod
    def fetch(order_id: int) -> dict:
        return {"id": order_id}
