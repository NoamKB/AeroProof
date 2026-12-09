"""Settings read from environment variables (or a local .env file).

No database or S3 settings here: the worker reaches data only through compliance-api (spec §4).
AWS credentials are not settings either: boto3 finds them itself (the EC2 instance role in
production, fake ones for moto locally).
"""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    aws_region: str = "eu-north-1"
    sqs_queue_url: str = ""  # required: the consumer stops (and /health turns 503) without it
    api_base_url: str = "http://compliance-api:8000"
    service_token: str = ""  # required: sent to /internal/* (decisions R14)
    git_sha: str = "dev"  # set by the Docker build; shown in /health


@lru_cache
def get_settings() -> Settings:
    return Settings()
