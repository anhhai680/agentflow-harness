"""gRPC clients and servers, read in C# and Node from the generated code's own names."""

from __future__ import annotations

import os

import pytest

from agentflow import graph_model as gm
from agentflow.graph_parse import Parser


@pytest.fixture(scope="module")
def exact():
    p = Parser(download=bool(os.environ.get("CI")))  # CI may download; a developer machine uses its cache
    if gm.is_coarse(p.languages.get("typescript", gm.COARSE_VERSION)):  # the grammars come as one locked set
        p.close()
        if os.environ.get("CI"):
            pytest.fail("the locked grammars did not start in CI")
        pytest.skip("the tree-sitter grammars are not in uv's cache: run `agentflow graph build` once with network access")
    yield p
    p.close()


def cs(exact, source: str):
    return exact.parse("Shop/Orders.cs", "csharp", source.encode())


def ts(exact, source: str, lang: str = "typescript", path: str = "src/orders.ts"):
    return exact.parse(path, lang, source.encode())


def grpc_calls(f) -> list[gm.Call]:
    return [c for c in f.calls if c.kind == "grpc"]


def rpc_routes(f) -> list[gm.Route]:
    return [r for r in f.routes if r.kind == "rpc"]


CS_CLIENT = """using Grpc.Net.Client;
namespace Shop;
public class Checkout
{
    public async Task Run(GrpcChannel channel, ReserveRequest req)
    {
        var c = new Orders.OrdersClient(channel);
        await c.ReserveAsync(req);
    }
}
"""


def test_csharp_client_call(exact):
    f = cs(exact, CS_CLIENT)
    assert grpc_calls(f) == [gm.Call("Reserve", "Orders/Reserve", 8, "client", "grpc")]


CS_FIELD = """using Grpc.Net.Client;
namespace Shop;
public class Checkout
{
    private readonly Orders.OrdersClient _orders;

    public Checkout(Orders.OrdersClient orders) { _orders = orders; }

    public void Run(ReserveRequest req)
    {
        var r = _orders.Reserve(req);
    }

    public void Other(Orders.OrdersClient c, ReserveRequest req)
    {
        c.Cancel(req);
        this._orders.Release(req);
    }
}
"""


def test_csharp_client_through_a_field(exact):
    f = cs(exact, CS_FIELD)
    assert grpc_calls(f) == [
        gm.Call("Reserve", "Orders/Reserve", 11, "client", "grpc"),
        gm.Call("Cancel", "Orders/Cancel", 16, "client", "grpc"),
        gm.Call("Release", "Orders/Release", 17, "client", "grpc"),
    ]


def test_csharp_client_of_another_service_is_not_confused(exact):
    f = cs(exact, """using Grpc.Net.Client;
public class Checkout
{
    private Orders.OrdersClient _orders;
    private Stock.StockClient _stock;
    public void Run() { _stock.Count(r); _orders.Reserve(r); }
}
""")
    assert sorted(c.path for c in grpc_calls(f)) == ["Orders/Reserve", "Stock/Count"]


CS_SERVER = """using Grpc.Core;
namespace Shop;
public class OrdersService : Orders.OrdersBase
{
    public override Task<ReserveReply> Reserve(ReserveRequest request, ServerCallContext context)
    {
        return null;
    }

    public Task NotAnOverride() => Task.CompletedTask;
}
"""


def test_csharp_server_override(exact):
    f = cs(exact, CS_SERVER)
    [route] = rpc_routes(f)
    assert (route.kind, route.method, route.path, route.line, route.handler) == (
        "rpc", "Reserve", "Orders/Reserve", 5, "OrdersService.Reserve")
    assert route.name == "" and route.doc == ""


def test_csharp_nested_class_handler_is_qualified(exact):
    f = cs(exact, """using Grpc.Core;
namespace Shop;
public class Host
{
    public class OrdersService : Orders.OrdersBase
    {
        public override Task<R> Reserve(Q q, ServerCallContext c) => null;
    }
}
""")
    assert [r.handler for r in rpc_routes(f)] == ["Host.OrdersService.Reserve"]


NEST = """import { Controller, Inject, OnModuleInit } from "@nestjs/common";
import { ClientGrpc, GrpcMethod } from "@nestjs/microservices";

@Controller()
export class OrdersController implements OnModuleInit {
  private orders: OrdersClient;

  constructor(@Inject("ORDERS") private readonly client: ClientGrpc) {}

  onModuleInit() {
    this.orders = this.client.getService<OrdersClient>("Orders");
  }

  place(x: unknown) {
    return this.orders.reserve(x);
  }

  @GrpcMethod("Orders", "Reserve")
  reserve(data: unknown) {
    return data;
  }
}
"""


def test_nest_grpc_client_and_method(exact):
    f = ts(exact, NEST)
    assert grpc_calls(f) == [gm.Call("reserve", "Orders/reserve", 15, "client", "grpc")]
    [route] = rpc_routes(f)
    assert (route.method, route.path, route.line, route.handler) == (
        "Reserve", "Orders/Reserve", 18, "OrdersController.reserve")


def test_nest_service_kept_in_a_local(exact):
    f = ts(exact, """import { ClientGrpc } from "@nestjs/microservices";
export function run(client: ClientGrpc) {
  const svc = client.getService<Orders>("Orders");
  svc.reserve(1);
  other.reserve(2);
}
""")
    assert grpc_calls(f) == [gm.Call("reserve", "Orders/reserve", 4, "client", "grpc")]


GRPC_JS = """import * as grpc from "@grpc/grpc-js";
import * as loader from "@grpc/proto-loader";
const def = loader.loadSync("orders.proto");
const proto = grpc.loadPackageDefinition(def) as any;
const client = new proto.shop.Orders("orders.internal.example:50051", grpc.credentials.createInsecure());
client.reserve({ id: 1 }, () => {});
client.close();
"""


def test_grpc_js_client_with_package(exact):
    f = ts(exact, GRPC_JS)
    [call] = grpc_calls(f)
    assert call == gm.Call("reserve", "shop.Orders/reserve", 6, "client", "grpc")  # `close` is no RPC
    assert "internal" not in repr(f)  # the literal host never crosses
    assert "50051" not in repr(f)


def test_grpc_js_client_in_javascript_through_require(exact):
    f = ts(exact, """const grpc = require("@grpc/grpc-js");
const proto = grpc.loadPackageDefinition(defn);
const c = new proto.shop.v1.Orders(addr, creds);
c.reserve(1);
""", "javascript", "src/orders.js")
    assert grpc_calls(f) == [gm.Call("reserve", "shop.v1.Orders/reserve", 4, "client", "grpc")]


def test_grpc_js_client_without_package(exact):
    f = ts(exact, """import { loadPackageDefinition, credentials } from "@grpc/grpc-js";
const proto = loadPackageDefinition(defn);
const c = new proto.Orders(addr, credentials.createInsecure());
c.reserve(1);
""")
    assert grpc_calls(f) == [gm.Call("reserve", "Orders/reserve", 4, "client", "grpc")]


def test_no_gate_no_fact(exact):
    f = cs(exact, CS_CLIENT.replace("using Grpc.Net.Client;", "using System;"))
    assert grpc_calls(f) == []
    f = cs(exact, CS_SERVER.replace("using Grpc.Core;", "using System;"))
    assert rpc_routes(f) == []
    f = ts(exact, NEST.replace("@nestjs/microservices", "./local"))
    assert grpc_calls(f) == [] and rpc_routes(f) == []
    f = ts(exact, GRPC_JS.replace("@grpc/grpc-js", "./grpc"))
    assert grpc_calls(f) == []


def test_a_base_that_names_itself(exact):
    f = cs(exact, """using Grpc.Core;
public class OrdersBase : OrdersBase.OrdersBase
{
    public override Task<R> Reserve(Q q, ServerCallContext c) => null;
}
public class Orders : Orders.OrdersBase
{
    public override Task<R> Reserve(Q q, ServerCallContext c) => null;
}
""")
    assert rpc_routes(f) == []
    assert "routes_skipped: 2" in f.notes


def test_a_hostile_name_is_not_stored(exact):
    f = ts(exact, """import { ClientGrpc } from "@nestjs/microservices";
export function run(client: ClientGrpc) {
  const a = client.getService("Ord/ers");
  a.reserve(1);
  const b = client.getService("Orders");
  b["re/serve"](1);
}
""")
    assert grpc_calls(f) == []


def test_a_huge_base_list_is_read_only_so_far(exact):
    bases = ", ".join(f"IFoo{i}" for i in range(500))
    f = cs(exact, f"""using Grpc.Core;
public class Late : {bases}, Orders.OrdersBase
{{
    public override Task<R> Reserve(Q q, ServerCallContext c) => null;
}}
""")
    assert rpc_routes(f) == []
