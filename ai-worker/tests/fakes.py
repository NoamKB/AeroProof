"""Test doubles for the assessment agent: a scripted chat model and a fake compliance-api.

ScriptedModel answers every model call with the next entry of its script, in order, and records
what it was asked. It supports the two ways the graph calls a model:
- `model.bind_tools(tools).invoke(messages)`: the next entry must be an AIMessage (use
  `tool_calls(...)` or `finish(...)`).
- `model.with_structured_output(Schema).invoke(messages)`: the next entry must be
  `Structured(Schema, data)`. `data` is validated against Schema like the real model's output:
  invalid data raises what langchain-anthropic raises (ValidationError for the default
  "function_calling" method, OutputParserException for "json_schema").
A call the script did not expect fails the test with the position and the kind expected.

FakeApi answers /internal/search, /chunks/{id}/section and /sections/resolve from a small
invented corpus, through the worker's real API client (httpx2.MockTransport): the agent's tools
run unchanged. It records every tool call it receives, in order, and every finding posted to
/internal/run-items/{id}/finding (answered as stored, without verifying anything).
"""

import itertools
import json
import re
from dataclasses import dataclass
from typing import Any

import httpx2
from langchain_core.exceptions import OutputParserException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel, ValidationError

CALL_IDS = itertools.count(1)


@dataclass
class Structured:
    schema: type[BaseModel]
    data: dict


def tool_calls(*calls: tuple[str, dict]) -> AIMessage:
    """An agent turn that calls tools: tool_calls(("search", {"query": "fuel"}))."""
    return AIMessage(
        content="",
        tool_calls=[{"name": n, "args": a, "id": f"call_{next(CALL_IDS)}"} for n, a in calls],
    )


def finish(text: str = "I have enough evidence.") -> AIMessage:
    """An agent turn without tool calls: the agent is done searching."""
    return AIMessage(content=text)


class ScriptedModel(BaseChatModel):
    script: list = []
    calls: list[tuple[str, list[BaseMessage]]] = []  # (kind, messages): kind is "agent" or a schema
    bound_tools: list[str] = []
    bound_kwargs: dict = {}  # what bind_tools got besides the tools, e.g. cache_control

    @property
    def _llm_type(self) -> str:
        return "scripted"

    @property
    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.calls]

    def next_entry(self, kind: str) -> Any:
        position = len(self.calls)
        if not self.script:
            raise AssertionError(f"model call {position + 1} ({kind}) is not in the script")
        entry = self.script.pop(0)
        expected = entry.schema.__name__ if isinstance(entry, Structured) else "agent"
        if expected != kind:
            raise AssertionError(
                f"model call {position + 1}: the graph asked for {kind}, the script has {expected}"
            )
        return entry

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        entry = self.next_entry("agent")
        self.calls.append(("agent", list(messages)))
        return ChatResult(generations=[ChatGeneration(message=entry)])

    def bind_tools(self, tools, **kwargs):
        self.bound_tools = [convert_to_openai_tool(t)["function"]["name"] for t in tools]
        self.bound_kwargs = kwargs
        return self

    def with_structured_output(self, schema, *, include_raw=False, method="function_calling", **kw):
        def answer(model_input):
            messages = self._convert_input(model_input).to_messages()
            entry = self.next_entry(schema.__name__)
            self.calls.append((schema.__name__, messages))
            raw = AIMessage(content=json.dumps(entry.data))
            try:
                parsed = schema.model_validate(entry.data)
            except ValidationError as exc:
                if method == "json_schema":
                    exc = OutputParserException(str(exc))
                if include_raw:
                    return {"raw": raw, "parsed": None, "parsing_error": exc}
                raise exc from None
            return {"raw": raw, "parsed": parsed, "parsing_error": None} if include_raw else parsed

        return RunnableLambda(answer)


# --- fake compliance-api ---------------------------------------------------------------------

# Invented manual text (no real manual content in Git)
CORPUS = [
    {
        "chunk_id": 11, "document_id": 1, "doc_type": "OM-A", "section_path": "8.3.a",
        "context": "OM-A > 8 Operating Procedures > 8.3 Fuel Policy",
        "text": "a. Final reserve fuel: the commander shall ensure that the final reserve fuel is "
        "not less than 30 minutes of flight. The fuel record is kept as described in "
        "Part A 8.4.b.",
    },
    {
        "chunk_id": 12, "document_id": 1, "doc_type": "OM-A", "section_path": "8.3.b",
        "context": "OM-A > 8 Operating Procedures > 8.3 Fuel Policy",
        "text": "b. Exception: on flights shorter than 40 minutes the final reserve may be reduced "
        "to 20 minutes with the approval of the chief pilot.",
    },
    {
        "chunk_id": 21, "document_id": 1, "doc_type": "OM-A", "section_path": "8.4.b",
        "context": "OM-A > 8 Operating Procedures > 8.4 Records",
        "text": "b. Fuel records: the planned and actual fuel quantities are recorded in the "
        "operational flight plan and kept for three months.",
    },
]  # fmt: skip
REFERENCES = {"part a 8.4.b": 21, "om-a 8.4.b": 21}  # what the fake resolver understands


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


class FakeApi:
    def __init__(self):
        self.calls: list[tuple[str, Any]] = []  # (tool, argument), in the order received
        self.findings: list[tuple[int, dict]] = []  # (run_item_id, body) of each POST finding

    @property
    def tools(self) -> list[str]:
        return [tool for tool, _ in self.calls]

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/internal/search":
            query = json.loads(request.content)["query"]
            self.calls.append(("search", query))
            scored = [(len(words(query) & words(c["text"])), c) for c in CORPUS]
            hits = [c for score, c in sorted(scored, key=lambda s: -s[0]) if score >= 2]
            results = [
                c | {"title": c["doc_type"], "page": None, "score": 0.03, "vector_rank": i + 1,
                     "text_rank": i + 1}
                for i, c in enumerate(hits)
            ]  # fmt: skip
            return httpx2.Response(200, json={"results": results})

        if match := re.fullmatch(r"/internal/chunks/(\d+)/section", path):
            chunk_id = int(match.group(1))
            self.calls.append(("read_section", chunk_id))
            chunk = next((c for c in CORPUS if c["chunk_id"] == chunk_id), None)
            if chunk is None:
                error = {"code": "chunk_not_found", "message": f"No chunk {chunk_id}"}
                return httpx2.Response(404, json={"error": error | {"request_id": "r"}})
            section = ".".join(chunk["section_path"].split(".")[:2])
            same = [c for c in CORPUS if c["section_path"].startswith(section + ".")]
            return httpx2.Response(200, json=section_out(chunk, section, same))

        if path == "/internal/sections/resolve":
            ref = request.url.params["ref"]
            self.calls.append(("follow_reference", ref))
            chunk_id = REFERENCES.get(ref.strip().lower())
            if chunk_id is None:
                return httpx2.Response(200, json={"found": False, "reason": f"{ref} not found"})
            chunk = next(c for c in CORPUS if c["chunk_id"] == chunk_id)
            return httpx2.Response(200, json=section_out(chunk, chunk["section_path"], [chunk]))

        if match := re.fullmatch(r"/internal/run-items/(\d+)/finding", path):
            finding = json.loads(request.content)
            self.findings.append((int(match.group(1)), finding))
            stored = {"ai_status": "covered", "updated": True, "dropped_quotes": []}
            return httpx2.Response(200, json={"run_item_id": int(match.group(1))} | stored)

        raise AssertionError(f"unexpected API call {request.method} {path}")


def section_out(chunk: dict, path: str, chunks: list[dict]) -> dict:
    return {
        "found": True, "reason": None, "document_id": chunk["document_id"],
        "doc_type": chunk["doc_type"], "title": chunk["doc_type"], "section_path": path,
        "context": chunk["context"], "truncated": False,
        "chunks": [
            {"chunk_id": c["chunk_id"], "section_path": c["section_path"], "page": None,
             "text": c["text"]}
            for c in chunks
        ],
    }  # fmt: skip
