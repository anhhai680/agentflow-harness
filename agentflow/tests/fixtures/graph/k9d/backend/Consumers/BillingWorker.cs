using Azure.Messaging.ServiceBus;

namespace Api.Consumers;

public class BillingWorker
{
    public void Start(ServiceBusClient client)
    {
        var processor = client.CreateProcessor("billing");
        processor.ProcessMessageAsync += OnMessage;
    }

    private Task OnMessage(ProcessMessageEventArgs args) => Task.CompletedTask;

    public async Task Replay(ServiceBusClient client, ServiceBusMessage message)
    {
        var sender = client.CreateSender("billing");
        await sender.SendMessageAsync(message);
    }
}
