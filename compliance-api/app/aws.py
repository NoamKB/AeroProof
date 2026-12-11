"""S3 and SQS access: the API owns the documents bucket and produces jobs (spec §4).

Credentials come from the environment: the EC2 instance role in production, fake keys locally.
Locally AWS_ENDPOINT_URL points boto3 at moto (docker-compose.local.yml).
"""

import json
import logging
import uuid
from functools import lru_cache

import boto3
from botocore.client import BaseClient
from botocore.config import Config

from app.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def s3_client() -> BaseClient:
    # SigV4 + region: presigned URLs (M2 step 6) are only valid in this form outside us-east-1
    config = Config(signature_version="s3v4")
    return boto3.client("s3", region_name=get_settings().aws_region, config=config)


@lru_cache
def sqs_client() -> BaseClient:
    return boto3.client("sqs", region_name=get_settings().aws_region)


class JobTooLarge(ValueError):
    """The message is over the queue's size limit; SQS would refuse it."""


def send_job(job_type: str, payload: dict) -> str:
    """Put one job on the queue; returns its job_id. Raises JobTooLarge before sending a message
    over the queue's limit, and botocore errors when SQS fails.

    Message body: {"job_type", "job_id", "payload"}, the shape ai-worker reads.
    """
    job_id = str(uuid.uuid4())
    body = json.dumps({"job_type": job_type, "job_id": job_id, "payload": payload})
    size = len(body.encode())
    if size > get_settings().sqs_max_message_bytes:
        raise JobTooLarge(f"{job_type} message is {size} bytes")
    sqs_client().send_message(QueueUrl=get_settings().sqs_queue_url, MessageBody=body)
    # The size, not the payload: a plan job carries the whole requirement library
    logger.info("job sent job_type=%s job_id=%s bytes=%s", job_type, job_id, size)
    return job_id
