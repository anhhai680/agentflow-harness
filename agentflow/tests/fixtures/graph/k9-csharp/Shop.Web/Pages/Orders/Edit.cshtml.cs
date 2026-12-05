using Microsoft.AspNetCore.Mvc.RazorPages;
using Shop.Core.Orders;

namespace Shop.Web.Pages.Orders;

public class EditModel : PageModel
{
    private readonly IOrderService _orders;

    public EditModel(IOrderService orders)
    {
        _orders = orders;
    }

    public void OnGet(int id)
    {
        _orders.Find(id);
    }

    public async Task OnPostAsync(int id)
    {
        await _orders.Place(id);
    }

    private void Helper()
    {
    }
}
