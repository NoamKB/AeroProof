"""The chat model for the assessment agent (decisions A7): Claude through langchain-anthropic.

Built from settings, so tests pass their own scripted model instead and never call the API.
Claude Opus 5.5 always thinks (adaptive) and rejects `temperature`, so neither is set; effort is
set explicitly because Opus 5.5 defaults to medium.
"""

from langchain_anthropic import ChatAnthropic

from worker.config import get_settings
from worker.errors import JobFailed

MAX_TOKENS = 16000  # per model call; non-streaming, so it stays below the SDK's HTTP timeout


def chat_model() -> ChatAnthropic:
    settings = get_settings()
    if not settings.anthropic_api_key:
        raise JobFailed("ANTHROPIC_API_KEY is not set", "model_not_configured")
    return ChatAnthropic(
        model=settings.chat_model,
        api_key=settings.anthropic_api_key,
        max_tokens=MAX_TOKENS,
        output_config={"effort": settings.chat_effort},
        max_retries=2,  # the SDK retries rate limits, overloads and connection errors itself
    )
