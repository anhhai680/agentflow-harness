using NServiceBus;
using Orders.Contracts;

namespace Web.Messaging;

public class NServiceBusPublisher
{
    public Task Ship(IMessageHandlerContext context, Guid id)
    {
        return context.Send(new ShipOrder(id));
    }
}
