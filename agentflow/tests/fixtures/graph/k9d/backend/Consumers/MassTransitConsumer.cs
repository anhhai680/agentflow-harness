using MassTransit;
using Orders.Contracts;

namespace Api.Consumers;

public class OrderConsumer : IConsumer<OrderPlaced>
{
    public Task Consume(ConsumeContext<OrderPlaced> context) => Task.CompletedTask;

    public async Task Replay(IPublishEndpoint bus, Guid id)
    {
        await bus.Publish(new OrderPlaced(id));
    }
}
