using Confluent.Kafka;

namespace Web.Messaging;

public class KafkaStream
{
    public async Task Report(IProducer<string, string> producer, Message<string, string> message)
    {
        await producer.ProduceAsync("order-results", message);
    }

    public void Listen(IConsumer<string, string> consumer)
    {
        consumer.Subscribe("orders.placed");
    }
}
