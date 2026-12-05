namespace Shop.Core.Orders;

public class OrderService : Repo, IOrderService
{
    private readonly ShopDb _db;
    private readonly IClock _clock;

    public OrderService(ShopDb db, IClock clock)
    {
        _db = db;
        _clock = clock;
    }

    public Task Place(int id)
    {
        Log("placing");
        var at = _clock.Now();
        _db.Orders.Add(new Order(id));
        return Task.CompletedTask;
    }

    public Order Find(int id)
    {
        return null;
    }
}
