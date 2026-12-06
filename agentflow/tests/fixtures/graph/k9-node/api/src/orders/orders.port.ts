import { Order } from "./order.entity";
import { PlaceOrder } from "./place-order";

export abstract class OrdersPort {
  abstract find(id: string): Promise<Order>;
  abstract place(cmd: PlaceOrder): Promise<Order>;
}
