import { Controller } from "@nestjs/common";
import { ClientProxy, EventPattern } from "@nestjs/microservices";

@Controller()
export class PricesController {
  constructor(private readonly client: ClientProxy) {}

  @EventPattern("prices.changed")
  handle(data: unknown) {}

  replay(data: unknown) {
    this.client.emit("prices.changed", data);
  }
}
