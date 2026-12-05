namespace Shop.Core.Orders;

public class SystemClock : IClock
{
    public DateTime Now() => DateTime.UtcNow;
}
