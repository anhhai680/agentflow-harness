using Azure.Messaging.ServiceBus;

namespace Web.Messaging;

public class ServiceBusPublisher
{
    public async Task Bill(ServiceBusClient client, ServiceBusMessage message)
    {
        var sender = client.CreateSender("billing");
        await sender.SendMessageAsync(message);
    }
}
