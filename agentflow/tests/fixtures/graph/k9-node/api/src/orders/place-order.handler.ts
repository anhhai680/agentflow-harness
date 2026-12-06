import { CommandHandler, ICommandHandler } from "@nestjs/cqrs";
import { OrdersPort } from "./orders.port";
import { PlaceOrder } from "./place-order";

@CommandHandler(PlaceOrder)
export class PlaceOrderHandler implements ICommandHandler<PlaceOrder> {
  constructor(private readonly orders: OrdersPort) {}

  execute(command: PlaceOrder) {
    return this.orders.place(command);
  }
}
