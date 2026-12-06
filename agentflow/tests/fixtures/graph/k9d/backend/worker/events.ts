import amqp from "amqplib";

function onPlaced(message: unknown) {}

function onEvent(message: unknown) {}

export async function start(channel: amqp.Channel) {
  channel.consume("orders.placed", onPlaced);
  channel.consume("events", onEvent);
}

export async function announce(channel: amqp.Channel) {
  channel.sendToQueue("orders.placed", Buffer.from("x"));
}
