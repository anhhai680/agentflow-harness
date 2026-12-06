from shop.api import create_order
from shop.services import CachedOrderService


def test_create_order_places_through_the_service():
    assert create_order({"item": "tea"}, CachedOrderService()).item == "tea"
