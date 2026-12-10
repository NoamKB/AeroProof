"""The test doubles behave like the real model and API where the agent depends on them."""

import httpx2
import pytest
from fakes import FakeApi, ScriptedModel, Structured, finish, tool_calls
from langchain_core.exceptions import OutputParserException
from langchain_core.tools import tool
from pydantic import ValidationError

from worker import api
from worker.agent.schemas import Decomposition
from worker.errors import ApiRejected


@tool
def search(query: str) -> str:
    """Search the manuals."""
    return query


def test_tool_turns_follow_the_script():
    model = ScriptedModel(script=[tool_calls(("search", {"query": "fuel"})), finish("done")])
    bound = model.bind_tools([search])

    first = bound.invoke([("user", "go")])
    second = bound.invoke([("user", "go")])

    assert model.bound_tools == ["search"]
    assert first.tool_calls[0]["name"] == "search" and first.tool_calls[0]["id"]
    assert second.tool_calls == [] and second.content == "done"
    assert model.kinds == ["agent", "agent"]


def test_structured_output_is_validated_like_the_real_model():
    model = ScriptedModel(script=[Structured(Decomposition, {"obligations": ["a", "b"]})])

    parsed = model.with_structured_output(Decomposition).invoke("requirement")

    assert parsed == Decomposition(obligations=["a", "b"])


@pytest.mark.parametrize(
    "method, error", [("function_calling", ValidationError), ("json_schema", OutputParserException)]
)
def test_invalid_structured_output_raises_what_langchain_raises(method, error):
    model = ScriptedModel(script=[Structured(Decomposition, {"obligations": []})])

    with pytest.raises(error):
        model.with_structured_output(Decomposition, method=method).invoke("requirement")


def test_include_raw_returns_the_parsing_error():
    model = ScriptedModel(script=[Structured(Decomposition, {"obligations": []})])

    out = model.with_structured_output(Decomposition, include_raw=True).invoke("r")

    assert out["parsed"] is None and out["parsing_error"] is not None


def test_a_call_out_of_script_order_names_what_was_expected():
    model = ScriptedModel(script=[finish()])

    with pytest.raises(AssertionError, match="asked for Decomposition, the script has agent"):
        model.with_structured_output(Decomposition).invoke("r")


def test_fake_api_through_the_real_client(monkeypatch):
    fake = FakeApi()
    client = httpx2.Client(transport=httpx2.MockTransport(fake.handle), base_url="http://api")
    monkeypatch.setattr(api, "api_client", lambda: client)

    hits = api.search("final reserve fuel")
    section = api.read_section(11)
    reference = api.resolve_reference("Part A 8.4.b")
    with pytest.raises(ApiRejected):
        api.read_section(999)

    assert hits[0]["chunk_id"] == 11
    assert [c["chunk_id"] for c in section["chunks"]] == [11, 12]  # all of section 8.3
    assert reference["chunks"][0]["chunk_id"] == 21
    assert fake.tools == ["search", "read_section", "follow_reference", "read_section"]
