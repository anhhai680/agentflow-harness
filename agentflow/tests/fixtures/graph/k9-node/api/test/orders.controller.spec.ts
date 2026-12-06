import { OrderService } from "../src/orders/order.service";
import { OrdersController } from "../src/orders/orders.controller";

export function showsAnOrder() {
  const service = new OrderService(undefined as never);
  const controller = new OrdersController(service, undefined as never);
  return controller.show("1");
}
