using Grpc.Core;
using Microsoft.EntityFrameworkCore;

var app = WebApplication.CreateBuilder(args).Build();
app.MapPost("/api/orders",OrdersEndpoint.Create);
app.MapGrpcService<OrdersService>();
app.Run();

public class Order
{
    public int Id;
}

public class ShopDb : DbContext
{
    public DbSet<Order> Orders { get; set; }
}

public static class OrdersEndpoint
{
    public static async Task Create(ShopDb db, Order order)
    {
        db.Orders.Add(order);
        await db.SaveChangesAsync();
    }
}

public class OrdersService : Orders.OrdersBase
{
    public override Task<ReserveReply> Reserve(ReserveRequest request, ServerCallContext context)
    {
        return Task.FromResult(new ReserveReply { Ok = true });
    }
}
