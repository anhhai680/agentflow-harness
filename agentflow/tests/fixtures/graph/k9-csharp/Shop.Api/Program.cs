using Shop.Api.Endpoints;
using Shop.Core.Orders;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddScoped<IOrderService, OrderService>();
builder.Services.AddSingleton<IClock, SystemClock>();
builder.Services.AddControllersWithViews();

var app = builder.Build();

var api = app.MapGroup("/api");
api.MapGet("/orders/{id}", (int id, IOrderService orders) => orders.Find(id));
api.MapPost("/orders", OrderEndpoints.Create);
app.MapControllerRoute(name: "default", pattern: "{controller=Home}/{action=Index}/{id?}");
app.Run();
