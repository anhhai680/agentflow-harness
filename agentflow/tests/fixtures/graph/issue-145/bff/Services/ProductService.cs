using System.Threading.Tasks;
using Bff.Urls;
using Shared.Http;

namespace Bff.Services;

public class ProductService
{
    private readonly ApiRequest _api;

    public ProductService(ApiRequest api) { _api = api; }

    public Task List() => _api.CallAPIGetAsync(ActionUrl.Product_X_ListByIds);
}
