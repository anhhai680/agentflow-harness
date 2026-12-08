import { PrismaClient } from "@prisma/client";
const prisma = new PrismaClient();
export class OrdersService {
  async list() { return prisma.order.findMany({ where: { open: true } }); }
}
