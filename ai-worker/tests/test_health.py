"""/health reports whether the consumer thread is alive.

TestClient is used without `with`, so the app's startup (lifespan) does not run and no real
consumer thread starts: each test puts its own fake thread on app.state.
"""

import pytest
from fastapi.testclient import TestClient

from worker.main import app

client = TestClient(app)


class FakeThread:
    def __init__(self, alive):
        self.alive = alive

    def is_alive(self):
        return self.alive


@pytest.fixture(autouse=True)
def reset_state():
    yield
    if hasattr(app.state, "consumer_thread"):
        del app.state.consumer_thread


def test_health_ok_when_consumer_running():
    app.state.consumer_thread = FakeThread(alive=True)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["consumer"] == "running"
    assert response.json()["service"] == "ai-worker"


@pytest.mark.parametrize(
    "thread", [FakeThread(alive=False), None], ids=["thread-dead", "no-thread"]
)
def test_health_503_when_consumer_not_running(thread):
    if thread is not None:
        app.state.consumer_thread = thread

    response = client.get("/health", headers={"X-Request-ID": "req-9"})

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "consumer_stopped",
            "message": "SQS consumer is not running",
            "request_id": "req-9",
        }
    }
