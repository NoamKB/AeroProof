"""What the assessment agent's model must produce (structured output), and what leaves the agent.

Decomposition: the `decompose` step's output. FinalAssessment: the `finalize` step's output, the
same shape as compliance-api's finding body (api.md #13) without model / prompt_version /
trace_id, which the job adds. The labels are proposals: compliance-api verifies every quote and
derives the status (A5, A9, A10).

The Field descriptions are part of what the model sees (they go into the schema it is given).
"""

from typing import Literal

from pydantic import BaseModel, Field

Label = Literal["covered", "contradicted", "not_found"]


class Decomposition(BaseModel):
    obligations: list[str] = Field(
        min_length=1,
        max_length=10,
        description="The separate duties the requirement contains, one per item, each "
        "checkable on its own. Keep the requirement's wording and language.",
    )


class Quote(BaseModel):
    chunk_id: int = Field(description="The chunk_id of the tool result the quote is copied from.")
    quote: str = Field(
        min_length=1,
        max_length=2000,
        description="Text copied exactly from that chunk: one contiguous passage, no '...'.",
    )


class ObligationAssessment(BaseModel):
    text: str = Field(min_length=1, description="The obligation, as decomposed.")
    label: Label = Field(
        description="covered: the manuals state it; contradicted: they state something "
        "incompatible; not_found: no evidence either way."
    )
    quotes: list[Quote] = Field(
        default=[], description="The evidence for the label; empty for not_found."
    )
    queries: list[str] = Field(default=[], description="The searches tried for this obligation.")


class FinalAssessment(BaseModel):
    obligations: list[ObligationAssessment] = Field(min_length=1)
    rationale: str = Field(min_length=1, description="Why each obligation got its label.")
    suggested_fix: str | None = Field(
        default=None, description="What the manual should add or change; null when all covered."
    )
