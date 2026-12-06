using RabbitMQ.Client;

namespace Web.Messaging;

public class RabbitPublisher
{
    public void Dispatch(IModel channel, byte[] body)
    {
        channel.BasicPublish("", "shipping-q", null, body);
        channel.BasicPublish("", "events", null, body);
    }
}
