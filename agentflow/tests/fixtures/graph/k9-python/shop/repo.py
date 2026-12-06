from sqlalchemy import select
from sqlalchemy.orm import Session

from shop.models import Order


class OrderRepo:
    session: Session

    def add(self, order: Order) -> None:
        self.session.add(order)

    def list(self) -> list[Order]:
        return list(self.session.scalars(select(Order)))
