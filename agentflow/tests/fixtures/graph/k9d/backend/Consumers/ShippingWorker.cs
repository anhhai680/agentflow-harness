using RabbitMQ.Client;

namespace Api.Consumers;

public class ShippingWorker
{
    public void Start(IModel channel, IBasicConsumer consumer)
    {
        channel.BasicConsume("shipping-q", true, consumer);
    }

    public void Replay(IModel channel, byte[] body)
    {
        channel.BasicPublish("", "shipping-q", null, body);
    }
}
