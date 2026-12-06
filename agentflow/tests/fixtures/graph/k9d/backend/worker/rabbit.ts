import amqp from "amqplib";

function onJob(message: unknown) {}

export async function listen(channel: amqp.Channel) {
  channel.consume("jobs", onJob);
}

export async function replay(channel: amqp.Channel) {
  channel.sendToQueue("jobs", Buffer.from("x"));
}
