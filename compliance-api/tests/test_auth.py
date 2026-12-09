"""Login, the two token checks, the error envelope on framework errors, the startup check."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth import hash_password, require_reviewer, require_service, verify_password
from app.config import Settings, check_required_settings, get_settings
from app.errors import register_error_handlers
from app.main import app

JWT_SECRET = "test-jwt-secret-that-is-at-least-32-characters"
SERVICE_TOKEN = "test-service-token"
PASSWORD = "correct horse battery staple"
PASSWORD_HASH = hash_password(PASSWORD)


@pytest.fixture(autouse=True)
def auth_settings(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("REVIEWER_USERNAME", "reviewer")
    monkeypatch.setenv("REVIEWER_PASSWORD_HASH", PASSWORD_HASH)
    monkeypatch.setenv("SERVICE_TOKEN", SERVICE_TOKEN)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


client = TestClient(app)

# A small app with one route per kind of caller, to test the two dependencies on their own
protected = FastAPI()
register_error_handlers(protected)


@protected.get("/reviewer-only")
def reviewer_only(username: str = Depends(require_reviewer)):
    return {"username": username}


@protected.get("/internal/worker-only", dependencies=[Depends(require_service)])
def worker_only():
    return {"ok": True}


protected_client = TestClient(protected)


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def login(username="reviewer", password=PASSWORD):
    return client.post("/auth/login", json={"username": username, "password": password})


# --- passwords --------------------------------------------------------------------------------


def test_password_hash_verifies_only_the_right_password():
    assert verify_password(PASSWORD, PASSWORD_HASH)
    assert not verify_password("wrong", PASSWORD_HASH)
    assert not verify_password(PASSWORD, "not-a-hash")
    assert "$" not in PASSWORD_HASH  # Docker Compose would read $... in .env as a variable


def test_same_password_hashes_differently():
    assert hash_password(PASSWORD) != hash_password(PASSWORD)  # random salt each time


# --- login ------------------------------------------------------------------------------------


def test_login_returns_a_12_hour_jwt_for_the_reviewer():
    response = login()

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 12 * 3600
    claims = jwt.decode(body["access_token"], JWT_SECRET, algorithms=["HS256"])
    assert claims["sub"] == "reviewer"


@pytest.mark.parametrize("username, password", [("reviewer", "wrong"), ("someone", PASSWORD)])
def test_login_failure_does_not_say_which_part_was_wrong(username, password):
    response = login(username, password)

    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "invalid_credentials"
    assert error["message"] == "Invalid username or password"


def test_login_with_missing_field_is_a_422_envelope_without_the_input():
    response = client.post("/auth/login", json={"username": "reviewer", "pasword": PASSWORD})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert "password" in error["message"]
    assert PASSWORD not in response.text  # never echo what was sent


# --- reviewer routes --------------------------------------------------------------------------


def test_reviewer_route_accepts_a_token_from_login():
    token = login().json()["access_token"]

    response = protected_client.get("/reviewer-only", headers=bearer(token))

    assert response.status_code == 200
    assert response.json() == {"username": "reviewer"}


HOUR = timedelta(hours=1)
EXPIRED = jwt.encode({"sub": "reviewer", "exp": datetime.now(UTC) - HOUR}, JWT_SECRET, "HS256")
FOREIGN = jwt.encode({"sub": "reviewer", "exp": datetime.now(UTC) + HOUR}, "x" * 40, "HS256")


@pytest.mark.parametrize(
    "headers",
    [
        {},  # no token
        bearer("not-a-jwt"),
        bearer(SERVICE_TOKEN),  # the worker's token is not accepted here
        bearer(EXPIRED),
        bearer(FOREIGN),  # signed with another secret
    ],
    ids=["none", "garbage", "service-token", "expired", "other-secret"],
)
def test_reviewer_route_rejects_anything_else(headers):
    response = protected_client.get("/reviewer-only", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"
    assert response.headers["WWW-Authenticate"] == "Bearer"


# --- internal routes --------------------------------------------------------------------------


def test_internal_route_accepts_the_service_token():
    response = protected_client.get("/internal/worker-only", headers=bearer(SERVICE_TOKEN))

    assert response.status_code == 200


@pytest.mark.parametrize("token", [None, "wrong-token", "reviewer-jwt"])
def test_internal_route_rejects_anything_else(token):
    if token == "reviewer-jwt":
        token = login().json()["access_token"]  # the reviewer's token is not accepted here
    headers = bearer(token) if token else {}

    response = protected_client.get("/internal/worker-only", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"


# --- envelope on framework errors, startup check ------------------------------------------------


def test_unknown_path_uses_the_error_envelope():
    response = client.get("/no-such-path", headers={"X-Request-ID": "req-1"})

    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "not_found", "message": "Not Found", "request_id": "req-1"}
    }


def test_startup_check_names_every_missing_setting():
    with pytest.raises(RuntimeError) as excinfo:
        check_required_settings(
            Settings(
                jwt_secret="short",
                reviewer_username="",
                reviewer_password_hash="plain",
                service_token="",
                openai_api_key="",
            )
        )

    message = str(excinfo.value)
    for name in (
        "JWT_SECRET",
        "REVIEWER_USERNAME",
        "REVIEWER_PASSWORD_HASH",
        "SERVICE_TOKEN",
        "OPENAI_API_KEY",
    ):
        assert name in message


def test_startup_check_needs_no_openai_key_with_the_fake_embedder():
    settings = get_settings().model_copy(update={"openai_api_key": "", "embeddings_fake": True})

    check_required_settings(settings)  # no error: local stack and tests


def test_startup_check_accepts_complete_settings():
    check_required_settings(get_settings())  # the fixture's settings: no error
