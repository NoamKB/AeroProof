"""SQS consumer: receive job messages, run them, acknowledge or release them.

Delivery is at-least-once: a message can arrive more than once, so jobs must be safe to repeat.
"""

import json
import logging
import threading

import boto3

from worker.api import api_ready
from worker.config import get_settings
from worker.jobs import report_final_failure, run_job

logger = logging.getLogger(__name__)

WAIT_TIME_SECONDS = 20  # long polling: wait up to 20 s for a message instead of polling in a loop
MAX_MESSAGES = 1  # one job at a time
RETRY_AFTER_ERROR_SECONDS = 5
API_WAIT_SECONDS = 5  # API not ready: wait this long, then ask again (nothing received meanwhile)
MAX_RECEIVES = 3  # must match the queue's redrive policy (maxReceiveCount, infra/README.md)
RETRY_DELAY_SECONDS = 30  # retry n waits n x 30 s (decisions R15)


# ---------------------------------------------------------------------------------------------
# poll_once and handle_message: the contract is below and in tests/test_consumer.py.
# ---------------------------------------------------------------------------------------------


def poll_once(sqs, queue_url: str, wait_seconds: int = WAIT_TIME_SECONDS) -> int:
    """Receive once from the queue and handle what arrived.

    - One receive call: at most MAX_MESSAGES messages, waiting up to `wait_seconds` for one,
      and asking SQS for each message's ApproximateReceiveCount attribute.
    - Call handle_message for each message received.
    - Return how many messages were received (0 when the wait ended with an empty queue).
    - An error from the receive call itself propagates: run_consumer logs it and retries.
    """
    response = sqs.receive_message(
        QueueUrl=queue_url,
        MessageSystemAttributeNames=["ApproximateReceiveCount"],
        MaxNumberOfMessages=MAX_MESSAGES,
        WaitTimeSeconds=wait_seconds,
    )

    # No "Messages" key at all when the wait ended with an empty queue
    messages = response.get("Messages", [])
    for message in messages:
        handle_message(sqs, queue_url, message)

    return len(messages)


def handle_message(sqs, queue_url: str, message: dict) -> None:
    """Handle one received message. Never raises because of a bad job.

    An error from the SQS calls themselves (delete / change visibility) propagates:
    run_consumer logs it and retries, and the message returns after its visibility timeout.

    `message` is one item of the receive response's "Messages" list: it has "Body",
    "ReceiptHandle" and "Attributes".

    - Success: delete the message, so SQS never delivers it again.
    - Failure (body is not JSON, the job raised): do NOT delete. Retry after a growing delay
      (decisions R15: 30 s, then 60 s) by setting the message's visibility timeout.
    - Failure on the last attempt (receive MAX_RECEIVES): report it to the API first, then make
      the message visible at once: on the next receive SQS moves it to the DLQ.
    - A failure that another attempt cannot fix (JobFailed with retryable=False, e.g.
      invalid_model_output, owner decision D3): report it like a last attempt, then delete the
      message. Releasing it would only redeliver it (SQS moves a message to the DLQ only after
      MAX_RECEIVES receives); the failure stays in the log, the Langfuse trace and the report.
    """
    receipt_handle = message["ReceiptHandle"]  # the token SQS needs for this receive
    receive_count = int(message["Attributes"].get("ApproximateReceiveCount", "1"))
    job = None

    try:
        job = json.loads(message["Body"])  # Body: a JSON string → dict
        logger.info(
            "job received job_id=%s job_type=%s receive_count=%s",
            job.get("job_id"),
            job.get("job_type"),
            receive_count,
        )
        run_job(job)
    except Exception as exc:
        retryable = getattr(exc, "retryable", True)  # any other exception: assume transient
        last_attempt = receive_count >= MAX_RECEIVES or not retryable
        logger.exception(
            "job failed message_id=%s receive_count=%s last_attempt=%s retryable=%s",
            message["MessageId"],
            receive_count,
            last_attempt,
            retryable,
        )
        if last_attempt and isinstance(job, dict):
            report_final_failure(job, exc)
        if not retryable:
            sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
            return
        delay = 0 if last_attempt else RETRY_DELAY_SECONDS * receive_count
        sqs.change_message_visibility(
            QueueUrl=queue_url, ReceiptHandle=receipt_handle, VisibilityTimeout=delay
        )
    else:
        sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)


# ---------------------------------------------------------------------------------------------
# Delegated: the loop around poll_once, run in a background thread by worker.main.
# ---------------------------------------------------------------------------------------------


def run_consumer(stop_event: threading.Event) -> None:
    """Poll until stop_event is set. The thread ending means the consumer is down (/health 503).

    Before each poll, check that compliance-api is ready; if not, wait and ask again without
    receiving anything, so no job uses up an attempt while the API is starting (after a server
    start or a deploy) or down. Limitation: the API can still fail while a job runs; that job
    fails and is retried as usual (R15), and if it was the last attempt and the failure cannot
    be reported, the document stays `processing` (runbook §4).
    """
    settings = get_settings()
    if not settings.sqs_queue_url or not settings.service_token:
        # Not started: /health answers 503, so a deploy without them fails visibly
        logger.error("SQS_QUEUE_URL or SERVICE_TOKEN is not set; consumer not started")
        return

    # Credentials come from boto3's default chain: the EC2 instance role in production.
    sqs = boto3.client("sqs", region_name=settings.aws_region)
    logger.info("consumer started queue=%s", settings.sqs_queue_url)

    api_was_ready = True  # log only when readiness changes, not every few seconds
    while not stop_event.is_set():
        if not api_ready():
            if api_was_ready:
                logger.warning(
                    "compliance-api not ready; not polling, checking every %s s", API_WAIT_SECONDS
                )
            api_was_ready = False
            stop_event.wait(API_WAIT_SECONDS)  # returns at once on shutdown
            continue
        if not api_was_ready:
            logger.info("compliance-api ready; polling")
        api_was_ready = True
        try:
            poll_once(sqs, settings.sqs_queue_url)
        except Exception:
            # e.g. network or permission error: keep the thread alive, wait, try again
            logger.exception("poll failed; retrying in %s s", RETRY_AFTER_ERROR_SECONDS)
            stop_event.wait(RETRY_AFTER_ERROR_SECONDS)

    logger.info("consumer stopped")
