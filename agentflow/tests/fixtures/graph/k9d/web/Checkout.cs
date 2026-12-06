using Grpc.Net.Client;
using MassTransit;
using Orders.Contracts;

var app = WebApplication.CreateBuilder(args).Build();
app.MapPost("/checkout", CheckoutController.Post);
app.Run();

public class CheckoutController
{
    public static async Task Post(HttpClient http, Orders.OrdersClient orders, IPublishEndpoint bus, Guid id)
    {
        await http.PostAsync("/api/orders", null);
        await orders.ReserveAsync(new ReserveRequest { Id = id.ToString() });
        await bus.Publish(new OrderPlaced(id));
    }
}
