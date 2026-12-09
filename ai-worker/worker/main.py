"""ai-worker entry point: uvicorn worker.main:app --port 8001

One process = one FastAPI app (only for /health) + one background thread running the SQS consumer.
Run a single uvicorn worker process: each process would start its own consumer thread.
"""

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from worker.config import get_settings
from worker.consumer import run_consumer
from worker.errors import error_response

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
# httpx2 logs every request URL at INFO, and a presigned URL grants access to a file
logging.getLogger("httpx2").setLevel(logging.WARNING)

SHUTDOWN_WAIT_SECONDS = 25  # a long poll lasts up to 20 s; the loop checks the stop flag after it


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: start the consumer in the background, so the app can still answer /health
    stop_event = threading.Event()
    thread = threading.Thread(
        target=run_consumer, args=(stop_event,), name="sqs-consumer", daemon=True
    )
    thread.start()
    app.state.consumer_thread = thread
    yield
    # Shutdown (docker stop): ask the loop to finish its current poll, then wait for it
    stop_event.set()
    thread.join(timeout=SHUTDOWN_WAIT_SECONDS)


app = FastAPI(title="AeroProof ai-worker", lifespan=lifespan)


@app.get("/health")
def health(request: Request):
    thread = getattr(request.app.state, "consumer_thread", None)
    if thread is None or not thread.is_alive():
        return error_response(request, 503, "consumer_stopped", "SQS consumer is not running")
    return {
        "status": "ok",
        "service": "ai-worker",
        "version": get_settings().git_sha,
        "consumer": "running",
    }
