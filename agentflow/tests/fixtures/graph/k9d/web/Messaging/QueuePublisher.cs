using Amazon.SQS;
using Amazon.SQS.Model;

namespace Web.Messaging;

public class QueuePublisher
{
    public async Task Audit(IAmazonSQS sqs)
    {
        await sqs.SendMessageAsync(new SendMessageRequest { QueueUrl = "https://sqs.us-east-1.amazonaws.com/123456789012/audit", MessageBody = "x" });
    }
}
