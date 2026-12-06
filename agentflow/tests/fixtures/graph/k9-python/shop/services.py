from abc import ABC, abstractmethod

from shop.models import Order
from shop.repo import OrderRepo


class OrderService(ABC):
    @abstractmethod
    def place(self, body: dict) -> Order: ...


class SqlOrderService(OrderService):
    def __init__(self, repo: OrderRepo):
        self.repo = repo

    def place(self, body: dict) -> Order:
        order = Order(**body)
        self.repo.add(order)
        return order


class CachedOrderService(OrderService):
    def place(self, body: dict) -> Order:
        return Order(**body)
