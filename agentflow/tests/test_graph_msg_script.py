"""graph_msg_script: Node message consumers and publishes, read from the messaging libraries' own names."""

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


def facts(exact, source: str, lang: str = "typescript", path: str = "src/orders.ts"):
    return exact.parse(path, lang, source.encode())


def msg_routes(f) -> list[tuple[str, int, str]]:
    return [(r.path, r.line, r.handler) for r in f.routes if r.kind == "msg"]


def msg_calls(f) -> list[tuple[str, int]]:
    return [(c.path, c.line) for c in f.calls if c.kind == "msg"]


NEST = """import { Controller } from "@nestjs/common";
import { ClientProxy, EventPattern, MessagePattern } from "@nestjs/microservices";

@Controller()
export class OrdersController {
  constructor(private readonly client: ClientProxy) {}

  @EventPattern("orders.placed")
  handle(data: unknown) {}

  @MessagePattern("orders.price")
  price(data: unknown) {}

  place(x: unknown) {
    this.client.emit("orders.placed", x);
  }
}
"""


def test_nest_event_and_message_patterns(exact):
    f = facts(exact, NEST)
    assert [r for r in f.routes if r.kind == "msg"] == [
        gm.Route("msg", "", "orders.placed", "", 8, "consume orders.placed", "", "OrdersController.handle"),
        gm.Route("msg", "", "orders.price", "", 11, "consume orders.price", "", "OrdersController.price")]
    assert f.calls == (gm.Call("", "orders.placed", 15, "client", "msg"),)


def test_nest_send_and_emit_are_read_only_on_a_client_proxy_receiver(exact):
    f = facts(exact, """import { ClientProxy } from "@nestjs/microservices";
import { EventEmitter } from "events";
export class Svc {
  constructor(private client: ClientProxy, private bus: EventEmitter) {}
  run() {
    this.client.send("orders.price", 1);
    this.bus.emit("orders.placed");
    this.bus.send("orders.shipped");
  }
}
""")
    assert msg_calls(f) == [("orders.price", 6)]


def test_a_nest_decorator_not_imported_from_microservices_is_no_fact(exact):
    f = facts(exact, """import { EventPattern } from "./mine";
export class C {
  @EventPattern("orders.placed")
  handle() {}
}
""")
    assert msg_routes(f) == []


def test_amqplib_consume_and_publish(exact):
    f = facts(exact, AMQP)
    assert msg_routes(f) == [("orders", 5, "onOrder")]
    assert msg_calls(f) == [("orders.done", 6), ("jobs", 7), ("events", 8)]
    assert f.routes[0] == gm.Route("msg", "", "orders", "", 5, "consume orders", "", "onOrder")


AMQP = """import amqp from "amqplib";
async function run(channel) {
  await amqp.connect("amqp://x");
  function onOrder(m) {}
  channel.consume("orders", onOrder);
  channel.publish("orders.done", "key", Buffer.from("x"));
  channel.sendToQueue("jobs", Buffer.from("x"));
  channel.publish("", "events", Buffer.from("x"));
}
"""


def test_kafkajs_subscribe_and_send(exact):
    f = facts(exact, """import { Kafka } from "kafkajs";
async function run(consumer, producer) {
  await consumer.subscribe({ topic: "orders.v1", fromBeginning: true });
  await producer.send({ topic: "orders.done", messages: [] });
}
""")
    assert msg_routes(f) == [("orders.v1", 3, "")]
    assert msg_calls(f) == [("orders.done", 4)]


def test_service_bus_receiver_and_sender(exact):
    f = facts(exact, """import { ServiceBusClient } from "@azure/service-bus";
const client = new ServiceBusClient("conn");
function handle(m) {}
const receiver = client.createReceiver("orders-in");
receiver.subscribe({ processMessage: handle, processError: async () => {} });
const sender = client.createSender("orders-out");
""")
    assert msg_routes(f) == [("orders-in", 4, "handle")]
    assert msg_calls(f) == [("orders-out", 6)]


def test_a_service_bus_receiver_with_an_inline_handler_has_none(exact):
    f = facts(exact, """import { ServiceBusClient } from "@azure/service-bus";
const receiver = client.createReceiver("orders-in");
receiver.subscribe({ processMessage: async (m) => {}, processError: async () => {} });
""")
    assert msg_routes(f) == [("orders-in", 2, "")]


def test_aws_commands_last_segment_only(exact):
    f = facts(exact, """import { SQSClient, ReceiveMessageCommand, SendMessageCommand } from "@aws-sdk/client-sqs";
import { PublishCommand } from "@aws-sdk/client-sns";
async function run(sqs, sns) {
  await sqs.send(new ReceiveMessageCommand({ QueueUrl: "https://sqs.us-east-1.amazonaws.com/123456789012/orders-in" }));
  await sqs.send(new SendMessageCommand({ QueueUrl: "https://sqs.us-east-1.amazonaws.com/123456789012/orders-out", MessageBody: "x" }));
  await sns.send(new PublishCommand({ TopicArn: "arn:aws:sns:us-east-1:123456789012:order-events" }));
}
""")
    assert msg_routes(f) == [("orders-in", 4, "")]
    assert msg_calls(f) == [("orders-out", 5), ("order-events", 6)]
    stored = repr(f.routes) + repr(f.calls)
    assert "123456789012" not in stored and "amazonaws" not in stored and "arn:" not in stored


def test_gated_reads_a_library_by_any_import_of_its_modules():
    from agentflow import graph_bind

    def imp(module: str) -> gm.Import:
        return gm.Import(module, "default", "x", 0, 1)

    assert graph_bind.gated("typescript", "rabbitmq", [imp("amqplib/callback_api")])
    assert graph_bind.gated("javascript", "aws", [imp("@aws-sdk/client-sns")])
    assert not graph_bind.gated("typescript", "rabbitmq", [imp("./amqplib")])
    assert not graph_bind.gated("typescript", "kafka", [imp("amqplib")])
    assert not graph_bind.gated("typescript", "rabbitmq", [])


def test_a_project_publish_without_the_import_is_no_fact(exact):
    f = facts(exact, """function run(bus, channel) {
  bus.publish("x", "y");
  channel.consume("q", h);
  bus.send({ topic: "t" });
}
""")
    assert msg_routes(f) == [] and msg_calls(f) == []


def test_a_library_gates_only_its_own_names(exact):
    f = facts(exact, """import { Kafka } from "kafkajs";
function run(channel) {
  channel.publish("orders.done", "key");
  channel.consume("orders", h);
}
""")
    assert msg_routes(f) == [] and msg_calls(f) == []


def test_hostile_names_node(exact):
    f = facts(exact, """import amqp from "amqplib";
import { Kafka } from "kafkajs";
async function run(channel, producer, region, b) {
  channel.publish("", "amqp://user:secret@10.0.0.1:5672/orders");
  await producer.send({ topic: "orders.*" });
  await producer.send({ topic: "AKIAIOSFODNN7EXAMPLE1234abcd" });
  await producer.send({ topic: "%s" });
  await producer.send({ topic: "a" + b });
  await producer.send({ topic: `orders-${region}` });
}
""".replace("%s", "x" * 10000))
    assert msg_calls(f) == [("orders", 4)]
    assert "calls_skipped: 3" in f.notes
    stored = repr(f.routes) + repr(f.calls)
    assert all(bad not in stored for bad in ("10.0.0.1", "5672", "secret", "amqp", "AKIA"))


def test_a_credential_looking_consumer_gives_no_route_and_a_note(exact):
    f = facts(exact, """import amqp from "amqplib";
function run(channel) { channel.consume("sk4Jd8s0Kd93nFg7Hq2L", h); channel.consume("orders.*", h); }
""")
    assert msg_routes(f) == [] and "routes_skipped: 2" in f.notes


def test_a_hostile_decorator_name_is_no_fact(exact):
    f = facts(exact, """import { EventPattern } from "@nestjs/microservices";
export class C {
  @EventPattern("orders.*")
  a() {}
  @EventPattern({ cmd: "sum" })
  b() {}
  @EventPattern("orders-" + region)
  c() {}
}
""")
    assert msg_routes(f) == [] and "routes_skipped: 1" in f.notes


def test_javascript_reads_the_same(exact):
    f = facts(exact, """const amqp = require("amqplib");
async function run(channel) {
  function onOrder(m) {}
  channel.consume("orders", onOrder);
  channel.sendToQueue("jobs", Buffer.from("x"));
}
""", "javascript", "src/orders.js")
    assert msg_routes(f) == [("orders", 4, "onOrder")]
    assert msg_calls(f) == [("jobs", 5)]


def test_a_lambda_consumer_has_no_handler(exact):
    f = facts(exact, """import amqp from "amqplib";
function run(channel) { channel.consume("orders", (m) => { channel.ack(m); }); }
""")
    assert msg_routes(f) == [("orders", 2, "")]


def test_a_this_handler_is_named_by_its_class(exact):
    f = facts(exact, """import amqp from "amqplib";
class W { start(channel) { channel.consume("orders", this.onOrder); } onOrder(m) {} }
""")
    assert msg_routes(f) == [("orders", 2, "W.onOrder")]


def test_a_member_chain_handler_is_named_as_written(exact):
    f = facts(exact, """import amqp from "amqplib";
function run(channel, handlers) { channel.consume("orders", handlers.onOrder); }
""")
    assert msg_routes(f) == [("orders", 2, "handlers.onOrder")]


def test_five_thousand_and_one_consumers_are_bounded(exact):
    body = 'import amqp from "amqplib";\n' + "".join(f'channel.consume("q{i}", h);\n' for i in range(gm.MAX_ROUTES + 1))
    f = facts(exact, body)
    assert len(f.routes) == gm.MAX_ROUTES
    assert any(n.startswith("routes_cut: ") for n in f.notes)
