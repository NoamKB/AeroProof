"""Planning (spec §5 ②, decisions A1; M7): a plain-language request → the requirements to assess.

One structured LLM call, not an agent: the request and the whole requirement library in, a
proposal out (included requirements with a reason, and the nearest excluded ones). compliance-api
stores it as the run's checklist, which the reviewer edits and approves. The proposal is checked
here against the library too: an id the model invented, or repeated, never leaves the worker.
"""

import logging

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from worker.agent.nodes import invoke_with_repair
from worker.agent.prompts import load_prompts
from worker.config import get_settings

logger = logging.getLogger(__name__)


class PlanItem(BaseModel):
    requirement_id: int = Field(description="The id in square brackets in the library.")
    include: bool = Field(description="true: assess it; false: a nearest excluded requirement.")
    reason: str = Field(min_length=1, description="One sentence, in the request's language.")


class PlanProposal(BaseModel):
    items: list[PlanItem] = Field(
        description="Every included requirement, then up to 5 nearest excluded ones."
    )


def library_lines(library: list[dict]) -> str:
    return "\n".join(f"[{r['id']}] {r['ref']} · {r['topic']}: {r['text']}" for r in library)


def checked(proposal: PlanProposal, library: list[dict]) -> list[dict]:
    """Only ids of the library, each once (the first mention wins)."""
    known = {r["id"] for r in library}
    seen: set[int] = set()
    items = []
    for item in proposal.items:
        if item.requirement_id not in known or item.requirement_id in seen:
            logger.warning("planner proposed requirement_id=%s: dropped", item.requirement_id)
            continue
        seen.add(item.requirement_id)
        items.append(item.model_dump())
    return items


def plan(
    model,
    request_text: str,
    library: list[dict],
    config: dict | None = None,
    prompt_version: str | None = None,
) -> list[dict]:
    """The proposal as [{requirement_id, include, reason}], checked against the library.
    prompt_version: a plan_* prompt; by default the PLAN_PROMPT_VERSION setting."""
    prompts = load_prompts(prompt_version or get_settings().plan_prompt_version)
    messages = [
        SystemMessage(prompts["select"]),
        HumanMessage(
            prompts["request"].format(
                request=request_text, count=len(library), library=library_lines(library)
            )
        ),
    ]
    structured = model.with_structured_output(PlanProposal, method="json_schema")
    if config is not None:
        structured = structured.with_config(config)
    proposal = invoke_with_repair(structured, messages, node_name="Planning")
    return checked(proposal, library)
