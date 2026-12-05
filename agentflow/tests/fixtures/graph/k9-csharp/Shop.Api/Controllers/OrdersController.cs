using MediatR;
using Microsoft.AspNetCore.Mvc;
using Shop.Core.Orders;

namespace Shop.Api.Controllers;

[ApiController]
[Route("api/[controller]")]
public class OrdersController : ControllerBase
{
    private readonly IOrderService _orders;
    private readonly IMediator _mediator;

    public OrdersController(IOrderService orders, IMediator mediator)
    {
        _orders = orders;
        _mediator = mediator;
    }

    [HttpPost]
    public async Task<OrderDto> Create(int id)
    {
        await _orders.Place(id);
        return await _mediator.Send(new PlaceOrder(id));
    }
}
