import { Repository } from "typeorm";
import { BaseService } from "./base.service";
import { Order } from "./order.entity";
import { OrdersPort } from "./orders.port";
import { PlaceOrder } from "./place-order";

export class OrderService extends BaseService implements OrdersPort {
  private cache = new Map<string, Order>();

  constructor(private readonly repo: Repository<Order>) {
    super();
  }

  async find(id: string) {
    this.log("find");
    return this.cache.get(id) as Order;
  }

  async place(cmd: PlaceOrder) {
    this.log("place");
    return this.repo.save(new Order(cmd.id));
  }
}
