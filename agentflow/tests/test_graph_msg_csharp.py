"""graph_msg_csharp: C# message consumers and publishes, read from the messaging libraries' own names."""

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


def facts(exact, source: str):
    return exact.parse("Shop/Handlers.cs", "csharp", source.encode())


def msg_routes(f) -> list[tuple[str, int, str]]:
    return [(r.path, r.line, r.handler) for r in f.routes if r.kind == "msg"]


def msg_calls(f) -> list[tuple[str, int]]:
    return [(c.path, c.line) for c in f.calls if c.kind == "msg"]


MASSTRANSIT = """using MassTransit;
namespace Shop;
public class OrderConsumer : IConsumer<OrderPlaced>
{
    public Task Consume(ConsumeContext<OrderPlaced> context) => Task.CompletedTask;
}
public class Checkout
{
    public async Task Run(IBus bus, Guid id)
    {
        await bus.Publish(new OrderPlaced(id));
    }
}
"""


def test_masstransit_consumer_and_publish(exact):
    f = facts(exact, MASSTRANSIT)
    assert [r for r in f.routes if r.kind == "msg"] == [
        gm.Route("msg", "", "type:OrderPlaced", "", 3, "consume type:OrderPlaced", "", "OrderConsumer.Consume")]
    assert f.calls == (gm.Call("", "type:OrderPlaced", 11, "client", "msg"),)


def test_masstransit_publish_and_send_forms(exact):
    f = facts(exact, """using MassTransit;
class Svc
{
    async Task Run(IPublishEndpoint publisher, ISendEndpoint sender, ConsumeContext ctx)
    {
        await publisher.Publish<Invoiced>(new { Id = 1 });
        await sender.Send(new Shipped { Id = 2 });
        await ctx.Publish(Helper());
        await ctx.Publish(new());
        await ctx.Publish<int>(5);
    }
}
""")
    assert msg_calls(f) == [("type:Invoiced", 6), ("type:Shipped", 7)]


def test_a_class_with_no_matching_method_is_its_own_handler_and_nested_names_are_dotted(exact):
    f = facts(exact, """using MassTransit;
class Outer
{
    class Inner : IConsumer<Order> { }
}
""")
    assert msg_routes(f) == [("type:Order", 4, "Outer.Inner")]


def test_nservicebus_handler(exact):
    f = facts(exact, """using NServiceBus;
public class ShipHandler : IHandleMessages<ShipOrder>
{
    public Task Handle(ShipOrder message, IMessageHandlerContext context)
    {
        return context.Send(new Shipped());
    }
}
""")
    assert msg_routes(f) == [("type:ShipOrder", 2, "ShipHandler.Handle")]
    assert msg_calls(f) == [("type:Shipped", 6)]


def test_service_bus_processor_and_sender(exact):
    f = facts(exact, """using Azure.Messaging.ServiceBus;
class Worker
{
    void Start(ServiceBusClient client)
    {
        var processor = client.CreateProcessor("orders");
        processor.ProcessMessageAsync += OnMessage;
        var sender = client.CreateSender("billing");
    }
}
""")
    assert msg_routes(f) == [("orders", 6, "OnMessage")]
    assert msg_calls(f) == [("billing", 8)]


def test_a_processor_field_assigned_in_another_method_still_finds_its_handler(exact):
    f = facts(exact, """using Azure.Messaging.ServiceBus;
class Worker
{
    private ServiceBusProcessor _processor;
    void Create(ServiceBusClient client) { _processor = client.CreateProcessor("orders"); }
    void Wire() { this._processor.ProcessMessageAsync += this.OnMessage; }
}
""")
    assert msg_routes(f) == [("orders", 5, "OnMessage")]


def test_lambda_consumer_has_no_handler(exact):
    f = facts(exact, """using Azure.Messaging.ServiceBus;
class Worker
{
    void Start(ServiceBusClient client)
    {
        var processor = client.CreateProcessor("orders");
        processor.ProcessMessageAsync += async args => { await Task.CompletedTask; };
    }
}
""")
    assert msg_routes(f) == [("orders", 6, "")]


def test_rabbitmq_consume_and_publish(exact):
    f = facts(exact, """using RabbitMQ.Client;
class Bus
{
    void Run(IModel channel, byte[] body)
    {
        channel.BasicConsume("orders-q", true, consumer);
        channel.BasicPublish("billing-ex", "ignored", null, body);
        channel.BasicPublish("", "shipping-q", null, body);
        channel.BasicPublish(exchange: "", routingKey: "named-q", basicProperties: null, body: body);
        channel.BasicPublish(exchange, "dynamic-exchange-so-nothing", null, body);
    }
}
""")
    assert msg_routes(f) == [("orders-q", 6, "")]
    assert msg_calls(f) == [("billing-ex", 7), ("shipping-q", 8), ("named-q", 9)]


def test_kafka_subscribe_and_produce(exact):
    f = facts(exact, """using Confluent.Kafka;
class Stream
{
    async Task Run(IConsumer<string, string> consumer, IProducer<string, string> producer, Message<string, string> m)
    {
        consumer.Subscribe("order-events");
        await producer.ProduceAsync("order-results", m);
        producer.Produce(topic: "order-audit", m);
        consumer.Subscribe(Topics());
    }
}
""")
    assert msg_routes(f) == [("order-events", 6, "")]
    assert msg_calls(f) == [("order-results", 7), ("order-audit", 8)]


def test_sqs_and_sns_last_segment_only(exact):
    f = facts(exact, """using Amazon.SQS;
using Amazon.SQS.Model;
using Amazon.SimpleNotificationService;
class Queues
{
    async Task Run(IAmazonSQS sqs, IAmazonSimpleNotificationService sns)
    {
        await sqs.ReceiveMessageAsync(new ReceiveMessageRequest { MaxNumberOfMessages = 5, QueueUrl = "https://sqs.us-east-1.amazonaws.com/123456789012/orders" });
        await sqs.SendMessageAsync(new SendMessageRequest { QueueUrl = "https://sqs.us-east-1.amazonaws.com/123456789012/billing", MessageBody = "x" });
        await sns.PublishAsync(new PublishRequest { TopicArn = "arn:aws:sns:us-east-1:123456789012:order-events" });
        await sqs.SendMessageAsync("https://sqs.us-east-1.amazonaws.com/123456789012/audit", "x");
    }
}
""")
    assert msg_routes(f) == [("orders", 8, "")]
    assert msg_calls(f) == [("billing", 9), ("order-events", 10), ("audit", 11)]
    stored = repr(f.routes) + repr(f.calls)
    assert "123456789012" not in stored and "amazonaws" not in stored and "arn:" not in stored


def test_no_gate_no_fact(exact):
    f = facts(exact, MASSTRANSIT.replace("using MassTransit;\n", ""))
    assert [r for r in f.routes if r.kind == "msg"] == [] and f.calls == ()


def test_a_library_gates_only_its_own_names(exact):
    f = facts(exact, """using Confluent.Kafka;
class Svc : IConsumer<OrderPlaced>
{
    async Task Run(IBus bus) { await bus.Publish(new OrderPlaced()); }
}
""")
    assert msg_routes(f) == [] and msg_calls(f) == []


def test_hostile_names(exact):
    f = facts(exact, """using RabbitMQ.Client;
using Confluent.Kafka;
class Bad
{
    void Run(IProducer<string, string> producer, IModel channel, byte[] body)
    {
        channel.BasicPublish("", "amqp://user:secret@10.0.0.1:5672/orders", null, body);
        producer.Produce("orders.*", null);
        producer.Produce("AKIAIOSFODNN7EXAMPLE1234abcd", null);
        producer.Produce("%s", null);
        producer.Produce("a" + b, null);
        producer.Produce($"orders-{region}", null);
    }
}
""".replace("%s", "x" * 10000))
    assert msg_calls(f) == [("orders", 7)]
    assert "calls_skipped: 3" in f.notes
    stored = repr(f.routes) + repr(f.calls)
    assert all(bad not in stored for bad in ("10.0.0.1", "5672", "secret", "amqp", "AKIA"))


def test_a_ten_thousand_character_topic_gives_no_fact_and_a_note(exact):
    f = facts(exact, 'using Confluent.Kafka;\nclass K { void R(IProducer<string, string> p) { p.Produce("' + "t" * 10000 + '", null); } }\n')
    assert msg_calls(f) == [] and "calls_skipped: 1" in f.notes


def test_a_credential_looking_topic_gives_no_fact_and_a_note(exact):
    f = facts(exact, 'using Confluent.Kafka;\nclass K { void R(IProducer<string, string> p) { p.Produce("sk4Jd8s0Kd93nFg7Hq2L", null); } }\n')
    assert msg_calls(f) == [] and "calls_skipped: 1" in f.notes


def test_a_wildcard_topic_gives_no_fact(exact):
    f = facts(exact, 'using Confluent.Kafka;\nclass K { void R(IConsumer<string, string> c) { c.Subscribe("orders.*"); } }\n')
    assert msg_routes(f) == []


def test_5000_consumers_are_bounded(exact):
    body = "using MassTransit;\n" + "".join(
        f"class C{i} : IConsumer<A{i}>, IConsumer<B{i}> {{ }}\n" for i in range(5000))
    f = facts(exact, body)
    assert len(f.routes) == gm.MAX_ROUTES
    assert any(n.startswith("routes_cut: ") for n in f.notes)
