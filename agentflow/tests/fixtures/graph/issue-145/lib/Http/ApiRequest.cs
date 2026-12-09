using System.Net.Http;
using System.Threading.Tasks;

namespace Shared.Http;

public class ApiRequest
{
    private readonly HttpClient _client;

    public ApiRequest(HttpClient client) { _client = client; }

    public Task<HttpResponseMessage> CallAPIGetAsync(string pURI) => _client.GetAsync(pURI);
}
