using Shop.Core.Orders;

namespace Shop.Api.Endpoints;

public static class OrderEndpoints
{
    public static async Task<IResult> Create(int id, IOrderService orders)
    {
        await orders.Place(id);
        return Results.Ok();
    }
}
