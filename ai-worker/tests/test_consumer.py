"""poll_once / handle_message against an in-memory SQS (moto), and the run_consumer loop."""

import json
import threading
import time
from types import SimpleNamespace

import boto3
import httpx2
import pytest
from moto import mock_aws

from worker import api, consumer
from worker.consumer import handle_message, poll_once
from worker.errors import JobFailed

REGION = "eu-north-1"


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
def test_failed_message_is_kept_but_hidden_until_the_retry(queues, body):
    sqs, queue_url, _ = queues
    send(sqs, queue_url, body)

    assert poll_once(sqs, queue_url, wait_seconds=0) == 1

    # Not deleted, and not receivable now: it comes back after the retry delay (R15)
    assert receive_again(sqs, queue_url) == []
    assert count(sqs, queue_url, "ApproximateNumberOfMessagesNotVisible") == 1


class RecordingSqs:
    """Records what handle_message asks SQS to do with a message."""

    def __init__(self):
        self.calls = []

    def change_message_visibility(self, VisibilityTimeout, **_):
        self.calls.append(("retry_after", VisibilityTimeout))

    def delete_message(self, **_):
        self.calls.append(("delete",))


def failing_message(receive_count, body=None):
    return {
        "MessageId": "m-1",
        "ReceiptHandle": "r-1",
        "Body": body or ping("fail-2", fail=True),
        "Attributes": {"ApproximateReceiveCount": str(receive_count)},
    }


@pytest.mark.parametrize("receive_count, delay", [(1, 30), (2, 60), (3, 0)])
def test_retry_delay_grows_and_the_last_attempt_is_released_at_once(receive_count, delay):
    sqs = RecordingSqs()

    handle_message(sqs, "queue-url", failing_message(receive_count))

    assert sqs.calls == [("retry_after", delay)]


def test_only_the_last_attempt_reports_the_failure(monkeypatch):
    reported = []
    monkeypatch.setattr(consumer, "report_final_failure", lambda job, exc: reported.append(job))

    handle_message(RecordingSqs(), "queue-url", failing_message(2))
    assert reported == []

    handle_message(RecordingSqs(), "queue-url", failing_message(3))
    assert [job["job_id"] for job in reported] == ["fail-2"]


def test_unparseable_message_on_last_attempt_reports_nothing(monkeypatch):
    reported = []
    monkeypatch.setattr(consumer, "report_final_failure", lambda job, exc: reported.append(job))

    handle_message(RecordingSqs(), "queue-url", failing_message(3, body="not json"))

    assert reported == []  # no job to report on; it still goes to the DLQ


def test_always_failing_job_ends_in_dlq_after_three_receives(queues, monkeypatch):
    sqs, queue_url, dlq_url = queues
    monkeypatch.setattr(consumer, "RETRY_DELAY_SECONDS", 0)  # skip the waits, keep the flow
    send(sqs, queue_url, ping("fail-dlq", fail=True))

    for _ in range(3):
        assert poll_once(sqs, queue_url, wait_seconds=0) == 1

    # 4th receive: SQS moves the message to the DLQ instead of delivering it
    assert poll_once(sqs, queue_url, wait_seconds=0) == 0
    assert count(sqs, dlq_url, "ApproximateNumberOfMessages") == 1


# ---------------------------------------------------------------------------------------------
# run_consumer: poll only while compliance-api is ready; stop promptly on shutdown.
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer, ready",
    [(200, True), (503, False), ("refused", False)],
    ids=["healthy", "db-unavailable", "connection-refused"],
)
def test_api_ready(monkeypatch, answer, ready):
    def handler(request):
        assert request.url.path == "/health"
        if answer == "refused":
            raise httpx2.ConnectError("connection refused")
        return httpx2.Response(answer, json={})

    client = httpx2.Client(transport=httpx2.MockTransport(handler), base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)

    assert api.api_ready() is ready


@pytest.fixture
def consumer_env(monkeypatch):
    """run_consumer with settings present and SQS replaced: no AWS, no network."""
    settings = SimpleNamespace(aws_region=REGION, sqs_queue_url="queue-url", service_token="t")
    monkeypatch.setattr(consumer, "get_settings", lambda: settings)
    monkeypatch.setattr(consumer.boto3, "client", lambda *args, **kwargs: "sqs")
    polls = []
    monkeypatch.setattr(consumer, "poll_once", lambda sqs, queue_url: polls.append(queue_url))
    return polls


def test_waits_without_polling_until_the_api_is_ready(monkeypatch, consumer_env):
    polls = consumer_env
    stop = threading.Event()
    answers = iter([False, False, True])
    checks = []

    def api_ready():
        checks.append(len(polls))  # how many polls had happened at each check
        ready = next(answers)
        if ready:
            stop.set()  # end the loop after this poll
        return ready

    monkeypatch.setattr(consumer, "api_ready", api_ready)
    monkeypatch.setattr(consumer, "API_WAIT_SECONDS", 0)

    consumer.run_consumer(stop)

    assert checks == [0, 0, 0]  # nothing received while the API was not ready
    assert polls == ["queue-url"]  # one poll, once it was


def test_shutdown_while_waiting_for_the_api_returns_at_once(monkeypatch, consumer_env):
    polls = consumer_env
    monkeypatch.setattr(consumer, "api_ready", lambda: False)
    monkeypatch.setattr(consumer, "API_WAIT_SECONDS", 30)  # far longer than the test may take
    stop = threading.Event()
    thread = threading.Thread(target=consumer.run_consumer, args=(stop,))
    thread.start()
    time.sleep(0.1)  # let it reach the wait

    started = time.monotonic()
    stop.set()  # what worker.main does on docker stop
    thread.join(timeout=5)

    assert not thread.is_alive()
    assert time.monotonic() - started < 2  # the wait ended with the stop, not after 30 s
    assert polls == []


# ---------------------------------------------------------------------------------------------
# A failure that another attempt cannot fix (owner decision D3): no retry.
# ---------------------------------------------------------------------------------------------


def not_retryable(job):
    raise JobFailed("still invalid after the repair", "invalid_model_output", retryable=False)


def test_a_non_retryable_failure_is_reported_and_deleted_at_once(monkeypatch):
    reported = []
    monkeypatch.setattr(consumer, "run_job", not_retryable)
    monkeypatch.setattr(consumer, "report_final_failure", lambda job, exc: reported.append(exc))
    sqs = RecordingSqs()

    handle_message(sqs, "queue-url", failing_message(1))  # the first attempt

    assert sqs.calls == [("delete",)]
    assert [exc.error_code for exc in reported] == ["invalid_model_output"]


def test_a_non_retryable_failure_is_never_received_again(queues, monkeypatch):
    sqs, queue_url, dlq_url = queues
    monkeypatch.setattr(consumer, "run_job", not_retryable)
    send(sqs, queue_url, ping("bad-output"))

    assert poll_once(sqs, queue_url, wait_seconds=0) == 1

    assert count(sqs, queue_url, "ApproximateNumberOfMessages") == 0
    assert count(sqs, queue_url, "ApproximateNumberOfMessagesNotVisible") == 0
    assert count(sqs, dlq_url, "ApproximateNumberOfMessages") == 0
