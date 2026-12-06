using Confluent.Kafka;

namespace Api.Consumers;

public class ResultsStream
{
    public void Listen(IConsumer<string, string> consumer)
    {
        consumer.Subscribe("order-results");
    }

    public async Task Replay(IProducer<string, string> producer, Message<string, string> message)
    {
        await producer.ProduceAsync("order-results", message);
    }
}
