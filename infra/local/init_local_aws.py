"""Create the local fake AWS resources in moto, with the same settings as production.

Run by the aws-init service in docker-compose.local.yml. moto keeps everything in memory, so
this runs on every `up`. Production resources are created once by the owner (infra/README.md).
"""

import json
import os

import boto3

QUEUE_NAME = "aeroproof-jobs"
DLQ_NAME = "aeroproof-jobs-dlq"
VISIBILITY_TIMEOUT_SECONDS = 900  # 15 min: longer than the slowest job
MAX_RECEIVES = 3  # after the 3rd failed receive, SQS moves the message to the DLQ
DLQ_RETENTION_SECONDS = 14 * 24 * 3600  # 14 days to look at failed jobs

# boto3 reads AWS_DEFAULT_REGION, not AWS_REGION: pass the region explicitly, like the services do
region = os.environ["AWS_REGION"]
sqs = boto3.client("sqs", region_name=region)
s3 = boto3.client("s3", region_name=region)

dlq_url = sqs.create_queue(
    QueueName=DLQ_NAME, Attributes={"MessageRetentionPeriod": str(DLQ_RETENTION_SECONDS)}
)["QueueUrl"]
dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])["Attributes"][
    "QueueArn"
]

queue_url = sqs.create_queue(
    QueueName=QUEUE_NAME,
    Attributes={
        "VisibilityTimeout": str(VISIBILITY_TIMEOUT_SECONDS),
        "RedrivePolicy": json.dumps(
            {"deadLetterTargetArn": dlq_arn, "maxReceiveCount": str(MAX_RECEIVES)}
        ),
    },
)["QueueUrl"]

bucket = os.environ["S3_BUCKET"]
try:
    s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": region})
except s3.exceptions.BucketAlreadyOwnedByYou:
    pass  # aws-init ran again while moto kept running (create_queue is already repeat-safe)

print(f"queue:  {queue_url}")
print(f"dlq:    {dlq_url}")
print(f"bucket: {bucket}")
