import { Kafka } from "kafkajs";

export async function listen(consumer: any) {
  await consumer.subscribe({ topic: "shipments.v1", fromBeginning: true });
}

export async function replay(producer: any) {
  await producer.send({ topic: "shipments.v1", messages: [] });
}
