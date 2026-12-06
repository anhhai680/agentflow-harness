import { Module } from "@nestjs/common";
import { TypeOrmModule } from "@nestjs/typeorm";
import { OrdersController } from "./orders/orders.controller";
import { Order } from "./orders/order.entity";
import { OrderService, OrdersPort } from "./orders";

@Module({
  imports: [TypeOrmModule.forFeature([Order])],
  controllers: [OrdersController],
  providers: [{ provide: OrdersPort, useClass: OrderService }],
})
export class AppModule {}
