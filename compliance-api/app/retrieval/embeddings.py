"""Embeddings: the only code that calls the embedding model (decisions A8, R7).

OpenAI text-embedding-3-large, shortened to 1536 dimensions (the model supports it natively).
Texts go in batches of BATCH_SIZE: far below OpenAI's per-request limits (2,048 inputs and
300k tokens; our chunks are at most ~1,000 tokens), so a big manual is a few calls, not one per
chunk. The OpenAI library retries rate limits (429), timeouts and 5xx itself. If a batch still
fails, the whole call fails: the caller stores nothing and the worker's job is retried (review
focus #5), so a document never ends up half-embedded.
"""

import logging
import math
import re
import zlib
from functools import lru_cache

import openai

from app.config import get_settings
from app.errors import ApiError
from app.models import EMBEDDING_DIMENSIONS

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "text-embedding-3-large"
BATCH_SIZE = 100
MAX_RETRIES = 3  # per batch, with the library's exponential backoff
TIMEOUT_SECONDS = 60


class OpenAIEmbedder:
    def __init__(self, api_key: str):
        self.client = openai.OpenAI(
            api_key=api_key, max_retries=MAX_RETRIES, timeout=TIMEOUT_SECONDS
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            try:
                response = self.client.embeddings.create(
                    model=EMBEDDING_MODEL, input=batch, dimensions=EMBEDDING_DIMENSIONS
                )
            except openai.OpenAIError as exc:
                logger.error("embedding batch %s failed: %s", start // BATCH_SIZE, exc)
                raise ApiError(
                    503, "embeddings_unavailable", "The embedding service failed"
                ) from None
            # Each item carries the index of its input: keep the input order
            vectors.extend(item.embedding for item in sorted(response.data, key=lambda d: d.index))
        return vectors


class FakeEmbedder:
    """Deterministic vectors without network or cost: local stack and tests.

    Each word adds 1 to one dimension chosen by a stable hash, then the vector is normalized:
    texts sharing words get close vectors, so vector search behaves sensibly in tests.
    """

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self.vector(text) for text in texts]

    @staticmethod
    def vector(text: str) -> list[float]:
        values = [0.0] * EMBEDDING_DIMENSIONS
        for word in re.findall(r"\w+", text.lower()):
            values[zlib.crc32(word.encode()) % EMBEDDING_DIMENSIONS] += 1.0
        norm = math.sqrt(sum(v * v for v in values)) or 1.0
        values = [v / norm for v in values]
        if not any(values):  # no words at all: any fixed unit vector (cosine needs a norm)
            values[0] = 1.0
        return values


@lru_cache
def get_embedder() -> OpenAIEmbedder | FakeEmbedder:
    """FastAPI dependency. Tests override it with FakeEmbedder."""
    settings = get_settings()
    if settings.embeddings_fake:
        return FakeEmbedder()
    return OpenAIEmbedder(settings.openai_api_key)


def embedded_text(context: str, text: str) -> str:
    """What is embedded for a chunk: its place in the manual + its text (decisions A16)."""
    return f"{context}\n\n{text}" if context else text
