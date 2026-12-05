namespace Shop.Core.Orders;

public class FrozenClock : IClock
{
    public DateTime Now() => DateTime.MinValue;
}
