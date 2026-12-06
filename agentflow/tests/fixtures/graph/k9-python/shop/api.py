from fastapi import APIRouter, Depends

from shop.deps import get_order_service
from shop.services import OrderService

router = APIRouter(prefix="/orders")


@router.post("")
def create_order(body: dict, svc: OrderService = Depends(get_order_service)):
    return svc.place(body)
