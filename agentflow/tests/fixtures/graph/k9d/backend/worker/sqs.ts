import { SQSClient, ReceiveMessageCommand, SendMessageCommand } from "@aws-sdk/client-sqs";

export async function poll(sqs: SQSClient) {
  await sqs.send(new ReceiveMessageCommand({ QueueUrl: "https://sqs.us-east-1.amazonaws.com/123456789012/audit-js" }));
}

export async function replay(sqs: SQSClient) {
  await sqs.send(new SendMessageCommand({ QueueUrl: "https://sqs.us-east-1.amazonaws.com/123456789012/audit-js", MessageBody: "x" }));
}
