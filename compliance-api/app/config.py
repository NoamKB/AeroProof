"""Settings read from environment variables (or a local .env file)."""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # e.g. postgresql+psycopg://aeroproof:secret@localhost:5432/aeroproof
    database_url: str = "postgresql+psycopg://aeroproof:aeroproof@localhost:5432/aeroproof"
    aws_region: str = "eu-north-1"
    s3_bucket: str = ""  # used from M2 (document upload)
    sqs_queue_url: str = ""  # used from M2 (job enqueue)
    git_sha: str = "dev"  # set by the Docker build; shown in /health

    # Auth (decisions R14). Secrets: empty here, set in .env / Parameter Store. The API refuses
    # to start without them (check_auth_settings), so a missing secret can never mean "no auth".
    jwt_secret: str = ""  # signs the reviewer's JWTs; at least 32 characters
    jwt_expire_hours: int = 12
    reviewer_username: str = ""
    reviewer_password_hash: str = ""  # from: uv run python -m app.auth hash-password
    service_token: str = ""  # shared with ai-worker for /internal/*


@lru_cache
def get_settings() -> Settings:
    return Settings()


def check_auth_settings(settings: Settings) -> None:
    """Raise if an auth setting is missing or malformed. Called once at API startup."""
    problems = []
    if len(settings.jwt_secret) < 32:
        problems.append("JWT_SECRET (at least 32 characters)")
    if not settings.reviewer_username:
        problems.append("REVIEWER_USERNAME")
    if not settings.reviewer_password_hash.startswith("scrypt:"):
        problems.append("REVIEWER_PASSWORD_HASH (scrypt:...)")
    if not settings.service_token:
        problems.append("SERVICE_TOKEN")
    if problems:
        raise RuntimeError("Missing or invalid settings: " + ", ".join(problems))
