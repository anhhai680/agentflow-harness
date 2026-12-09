using Microsoft.AspNetCore.Mvc;

namespace Provider.Api;

[ApiController]
[Route("v1/x")]
public class XController : ControllerBase
{
    [HttpGet("listbyids")]
    public IActionResult ListByIds() => Ok();
}
