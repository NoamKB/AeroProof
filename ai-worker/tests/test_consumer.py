"""Contract for poll_once / handle_message, against an in-memory SQS (moto). No real AWS."""

import json

import boto3
import pytest
from moto import mock_aws

from worker.consumer import poll_once

REGION = "eu-central-1"


@pytest.fixture
def queues(monkeypatch):
    """A jobs queue configured like production (15-min visibility, DLQ after 3 receives)."""
    # Fake credentials: even a bug cannot reach a real AWS account
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        sqs = boto3.client("sqs", region_name=REGION)
        dlq_url = sqs.create_queue(QueueName="aeroproof-jobs-dlq")["QueueUrl"]
        dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])[
            "Attributes"
        ]["QueueArn"]
        redrive = {"deadLetterTargetArn": dlq_arn, "maxReceiveCount": "3"}
        queue_url = sqs.create_queue(
            QueueName="aeroproof-jobs",
            Attributes={"VisibilityTimeout": "900", "RedrivePolicy": json.dumps(redrive)},
        )["QueueUrl"]
        yield sqs, queue_url, dlq_url


def send(sqs, queue_url, body):
    sqs.send_message(QueueUrl=queue_url, MessageBody=body)


def ping(job_id, fail=False):
    return json.dumps({"job_type": "ping", "job_id": job_id, "payload": {"fail": fail}})


def count(sqs, queue_url, attribute):
    attrs = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=[attribute])
    return int(attrs["Attributes"][attribute])


def receive_again(sqs, queue_url):
    """What a second consumer would get right now (no waiting)."""
    response = sqs.receive_message(
        QueueUrl=queue_url, WaitTimeSeconds=0, MessageSystemAttributeNames=["All"]
    )
    return response.get("Messages", [])


def test_empty_queue_returns_zero(queues):
    sqs, queue_url, _ = queues
    assert poll_once(sqs, queue_url, wait_seconds=0) == 0


def test_successful_job_is_deleted(queues):
    sqs, queue_url, _ = queues
    send(sqs, queue_url, ping("ok-1"))

    assert poll_once(sqs, queue_url, wait_seconds=0) == 1

    # Gone for good: neither waiting nor in flight
    assert count(sqs, queue_url, "ApproximateNumberOfMessages") == 0
    assert count(sqs, queue_url, "ApproximateNumberOfMessagesNotVisible") == 0


@pytest.mark.parametrize(
    "body",
    [
        ping("fail-1", fail=True),  # the job raised
        "this is not json",  # the body cannot be parsed
        json.dumps({"job_type": "no_such_job", "job_id": "x-1"}),  # unknown job type
    ],
    ids=["job-failed", "not-json", "unknown-job-type"],
)
def test_failed_message_is_kept_and_visible_again_now(queues, body):
    sqs, queue_url, _ = queues
    send(sqs, queue_url, body)

    assert poll_once(sqs, queue_url, wait_seconds=0) == 1

    # Not deleted, and receivable immediately (not after the 15-min visibility timeout)
    messages = receive_again(sqs, queue_url)
    assert len(messages) == 1
    assert messages[0]["Body"] == body
    assert messages[0]["Attributes"]["ApproximateReceiveCount"] == "2"


def test_always_failing_job_ends_in_dlq_after_three_receives(queues):
    sqs, queue_url, dlq_url = queues
    send(sqs, queue_url, ping("fail-dlq", fail=True))

    for _ in range(3):
        assert poll_once(sqs, queue_url, wait_seconds=0) == 1

    # 4th receive: SQS moves the message to the DLQ instead of delivering it
    assert poll_once(sqs, queue_url, wait_seconds=0) == 0
    assert count(sqs, dlq_url, "ApproximateNumberOfMessages") == 1
