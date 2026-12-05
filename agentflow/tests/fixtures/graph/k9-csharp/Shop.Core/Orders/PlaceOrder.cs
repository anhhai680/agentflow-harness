using MediatR;

namespace Shop.Core.Orders;

public class PlaceOrder : IRequest<OrderDto>
{
    public int Id;

    public PlaceOrder(int id)
    {
        Id = id;
    }
}
