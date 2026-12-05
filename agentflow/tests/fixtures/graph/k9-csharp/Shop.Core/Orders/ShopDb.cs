using Microsoft.EntityFrameworkCore;

namespace Shop.Core.Orders;

public class ShopDb : DbContext
{
    public DbSet<Order> Orders { get; set; }
}
