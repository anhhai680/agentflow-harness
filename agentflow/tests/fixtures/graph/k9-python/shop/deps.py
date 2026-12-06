from fastapi import Depends

from shop.repo import OrderRepo
from shop.services import SqlOrderService


def get_repo() -> OrderRepo:
    return OrderRepo()


def get_order_service(repo: OrderRepo = Depends(get_repo)) -> SqlOrderService:
    return SqlOrderService(repo)
