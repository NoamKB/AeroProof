"""Settings read from environment variables (or a local .env file).

No database or S3 settings here: the worker reaches data only through compliance-api (spec §4).
AWS credentials are not settings either: boto3 finds them itself (the EC2 instance role in
production, fake ones for moto locally).
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    aws_region: str = "eu-north-1"
    sqs_queue_url: str = ""  # required: the consumer stops (and /health turns 503) without it
    api_base_url: str = "http://compliance-api:8000"
    service_token: str = ""  # required: sent to /internal/* (decisions R14)
    git_sha: str = "dev"  # set by the Docker build; shown in /health

    # Assessment agent (M5). Without ANTHROPIC_API_KEY an assess_requirement job fails (and is
    # retried); ingestion does not need it
    anthropic_api_key: str = ""
    chat_model: str = "claude-opus-5-5"  # decisions A7
    chat_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    # Which assessment runs for every assess_requirement job (M6, decisions A24): an agent prompt
    # version, or the Simple RAG baseline. The value is stored on each finding as prompt_version.
    # Production default assess_v2 (decisions A25); keep it equal to prompts.PROMPT_VERSION
    assess_prompt_version: Literal["assess_v1", "baseline_v1", "assess_v2", "baseline_v2"] = (
        "assess_v2"
    )
    # Which planner prompt the plan_run job uses (M7). Production default plan_v2 (decisions A27):
    # V1's recall with twice its precision in the M7 planning eval
    plan_prompt_version: Literal["plan_v1", "plan_v2"] = "plan_v2"
    # Langfuse (decisions A6): tracing is off when the keys are empty (tests, local runs)
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"
    # Keeps local, AWS and M6 evaluation traces apart in one Langfuse project (decisions A23);
    # also prefixes the session id. Only these three: a typo stops the worker instead of
    # sending traces to Langfuse's "default" environment
    langfuse_tracing_environment: Literal["development", "production", "evaluation"] = "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
