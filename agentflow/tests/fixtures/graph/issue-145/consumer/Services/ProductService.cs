using System.Threading.Tasks;
using Consumer.Http;
using Consumer.Urls;

namespace Consumer.Services;

public class ProductService
{
    private readonly ApiRequest _api;

    public ProductService(ApiRequest api) { _api = api; }

    public Task List() => _api.CallAPIGetAsync(ActionUrl.Product_X_ListByIds);
}
