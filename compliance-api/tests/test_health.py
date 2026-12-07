from fastapi.testclient import TestClient

from app.health import check_database
from app.main import app

client = TestClient(app)


def test_health_ok_when_database_reachable():
    app.dependency_overrides[check_database] = lambda: True
    try:
        response = client.get("/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "compliance-api"
    assert body["db"] == "ok"


def test_health_returns_error_envelope_when_database_down():
    app.dependency_overrides[check_database] = lambda: False
    try:
        response = client.get("/health", headers={"X-Request-ID": "req-123"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "db_unavailable",
            "message": "Database is not reachable",
            "request_id": "req-123",
        }
    }
