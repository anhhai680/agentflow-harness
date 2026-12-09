using Microsoft.AspNetCore.Mvc;

namespace Bff.Api;

[ApiController]
[Route("v1/bff-x")]
public class OrdersController : ControllerBase
{
    [HttpGet("list")]
    public string List()
    {
        return "orders";
    }

    [HttpGet("{id}")]
    public string Get(int id)
    {
        return "order";
    }
}
