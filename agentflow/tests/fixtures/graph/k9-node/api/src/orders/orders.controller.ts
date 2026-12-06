import { Controller, Get, HttpCode, Post, UseGuards, UseInterceptors } from "@nestjs/common";
import { CommandBus } from "@nestjs/cqrs";
import { OrdersPort } from "./orders.port";
import { PlaceOrder } from "./place-order";

@Controller("orders")
export class OrdersController {
  constructor(private readonly orders: OrdersPort, private readonly commandBus: CommandBus) {}

  @UseGuards()
  @UseInterceptors()
  @HttpCode(200)
  @Get(":id")
  show(id: string) {
    return this.orders.find(id);
  }

  @Post()
  create(body: { id: string }) {
    return this.commandBus.execute(new PlaceOrder(body.id));
  }
}
