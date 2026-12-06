using Amazon.SQS;
using Amazon.SQS.Model;

namespace Api.Consumers;

public class AuditQueue
{
    public async Task Poll(IAmazonSQS sqs)
    {
        await sqs.ReceiveMessageAsync(new ReceiveMessageRequest { QueueUrl = "https://sqs.us-east-1.amazonaws.com/123456789012/audit" });
    }

    public async Task Replay(IAmazonSQS sqs)
    {
        await sqs.SendMessageAsync(new SendMessageRequest { QueueUrl = "https://sqs.us-east-1.amazonaws.com/123456789012/audit", MessageBody = "x" });
    }
}
