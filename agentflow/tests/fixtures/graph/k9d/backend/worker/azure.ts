import { ServiceBusClient } from "@azure/service-bus";

const client = new ServiceBusClient("connection");

function handleInvoice(message: unknown) {}

export function listen() {
  const receiver = client.createReceiver("invoices");
  receiver.subscribe({ processMessage: handleInvoice, processError: async () => {} });
}

export async function replay(body: unknown) {
  const sender = client.createSender("invoices");
  await sender.sendMessages({ body });
}
