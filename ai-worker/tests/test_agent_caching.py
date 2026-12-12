"""Prompt caching on the investigation loop (cost investigation, 2026-12-12).

The agent turns ask Anthropic for automatic caching: one top-level `cache_control`, so the API
caches the request up to its last block and the next turn reads that prefix from the cache.
Decompose and finalize are single requests and stay uncached; model, effort and tools unchanged.

The request tests build the real ChatAnthropic and stop it just before it sends: they check the
exact request body langchain-anthropic would give the Anthropic SDK. No network, no API key.
"""

import pytest
from fakes import ScriptedModel, tool_calls
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from worker.agent import model as model_module
from worker.agent.nodes import CACHE_CONTROL, agent, decompose, finalize
from worker.agent.prompts import load_prompts
from worker.config import Settings

PROMPTS = load_prompts()
REQUIREMENT = {
    "id": 3,
    "ref": "EVAL-FUEL-01",
    "topic": "Fuel",
    "text": "The operator shall require a final reserve fuel of at least 30 minutes.",
    "language": "en",
}
OBLIGATIONS = ["Final reserve fuel of at least 30 minutes"]


class Sent(Exception):
    """Raised instead of sending: carries the request body."""

    def __init__(self, payload: dict):
        self.payload = payload


@pytest.fixture
def claude(monkeypatch) -> ChatAnthropic:
    """The production chat model (worker.agent.model.chat_model), which never sends."""
    settings = Settings(anthropic_api_key="test-key")
    monkeypatch.setattr(model_module, "get_settings", lambda: settings)

    def capture(self, payload):
        raise Sent(payload)

    monkeypatch.setattr(ChatAnthropic, "_create", capture)
    return model_module.chat_model()


def sent(call) -> dict:
    with pytest.raises(Sent) as caught:
        call()
    return caught.value.payload


def state(messages: list | None = None) -> dict:
    return {
        "requirement": REQUIREMENT,
        "obligations": OBLIGATIONS,
        "messages": messages or [],
        "tool_call_count": 0,
    }


def test_agent_turns_bind_the_tools_with_automatic_caching():
    model = ScriptedModel(script=[tool_calls(("search", {"query": "final reserve fuel"}))])

    agent(state(), model, PROMPTS)

    assert CACHE_CONTROL == {"type": "ephemeral"}  # the default 5-minute lifetime
    assert model.bound_kwargs == {"cache_control": CACHE_CONTROL}


@pytest.mark.parametrize("later_turn", [False, True])
def test_every_agent_request_asks_for_top_level_caching(claude, later_turn):
    history = []
    if later_turn:
        call = {"name": "search", "args": {"query": "final reserve fuel"}, "id": "toolu_1"}
        history = [
            SystemMessage(PROMPTS["investigate"]),
            HumanMessage("Requirement EVAL-FUEL-01"),
            AIMessage(content="", tool_calls=[call]),
            ToolMessage(content="No matching evidence found.", tool_call_id="toolu_1"),
        ]

    payload = sent(lambda: agent(state(history), claude, PROMPTS))

    assert payload["cache_control"] == {"type": "ephemeral"}
    # Automatic caching only: no block-level breakpoint (the API allows 4 in all)
    assert "cache_control" not in str(payload["messages"]) + str(payload["system"])
    # Nothing else changed: model, effort, tools
    settings = model_module.get_settings()
    assert payload["model"] == settings.chat_model == "claude-opus-5-5"
    assert payload["output_config"]["effort"] == settings.chat_effort == "high"
    assert sorted(t["name"] for t in payload["tools"]) == [
        "follow_reference",
        "read_section",
        "search",
    ]


def test_decompose_and_finalize_requests_are_not_cached(claude):
    investigation = [HumanMessage("Requirement EVAL-FUEL-01"), AIMessage("Nothing found.")]

    for payload in (
        sent(lambda: decompose(state(), claude, PROMPTS)),
        sent(lambda: finalize(state(investigation), claude, PROMPTS)),
    ):
        assert "cache_control" not in str(payload)
        assert payload["output_config"]["effort"] == "high"
