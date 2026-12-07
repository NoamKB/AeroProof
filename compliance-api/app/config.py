"""Settings read from environment variables (or a local .env file)."""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # e.g. postgresql+psycopg://aeroproof:secret@localhost:5432/aeroproof
    database_url: str = "postgresql+psycopg://aeroproof:aeroproof@localhost:5432/aeroproof"
    aws_region: str = "eu-central-1"
    s3_bucket: str = ""  # used from M2 (document upload)
    sqs_queue_url: str = ""  # used from M2 (job enqueue)
    git_sha: str = "dev"  # set by the Docker build; shown in /health


@lru_cache
def get_settings() -> Settings:
    return Settings()
