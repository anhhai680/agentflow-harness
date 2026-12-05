using Microsoft.AspNetCore.Mvc;
using Shop.Web.Models;

namespace Shop.Web.Controllers;

public class HomeController : Controller
{
    public IActionResult Index()
    {
        return View(new HomeModel());
    }

    [HttpPost]
    public IActionResult Save(HomeModel model)
    {
        return View("Saved");
    }
}
