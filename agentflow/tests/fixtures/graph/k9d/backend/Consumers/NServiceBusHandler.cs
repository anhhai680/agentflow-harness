using NServiceBus;
using Orders.Contracts;

namespace Api.Consumers;

public class ShipHandler : IHandleMessages<ShipOrder>
{
    public Task Handle(ShipOrder message, IMessageHandlerContext context)
    {
        return Task.CompletedTask;
    }

    public Task Replay(IMessageHandlerContext context, Guid id)
    {
        return context.Send(new ShipOrder(id));
    }
}
