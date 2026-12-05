namespace Shop.Core.Orders;

public interface IOrderService
{
    Task Place(int id);

    Order Find(int id);
}
