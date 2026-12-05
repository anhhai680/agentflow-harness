using MediatR;

namespace Shop.Core.Orders;

public class PlaceOrderHandler : IRequestHandler<PlaceOrder, OrderDto>
{
    private readonly IOrderService _orders;

    public PlaceOrderHandler(IOrderService orders)
    {
        _orders = orders;
    }

    public async Task<OrderDto> Handle(PlaceOrder request, CancellationToken ct)
    {
        await _orders.Place(request.Id);
        return new OrderDto();
    }
}
