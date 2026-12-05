using Shop.Core.Orders;

namespace Shop.Tests;

public class OrderServiceTests
{
    public void Place_stores_the_order()
    {
        IOrderService service = new OrderService(null, new FrozenClock());
        service.Place(1);
    }
}
