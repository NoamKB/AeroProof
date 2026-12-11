"""Planning (M7): one structured call, the proposal checked against the library, the plan_run job.
Scripted model, no network. All text invented."""

from typing import get_args

import pytest
from tests.fakes import ScriptedModel, Structured

from worker import jobs
from worker.agent.prompts import load_prompts
from worker.config import Settings
from worker.errors import JobFailed
from worker.planning import PlanProposal, plan


def requirement(id_, ref, topic, text):
    return {"id": id_, "ref": ref, "topic": topic, "text": text, "language": "en"}


LIBRARY = [
    requirement(11, "EVAL-F1", "Fuel", "Carry final reserve fuel."),
    requirement(12, "EVAL-F2", "Fuel", "Record fuel uplift."),
    requirement(13, "EVAL-T1", "Training", "Hold a line check."),
]


def proposal(*items) -> Structured:
    return Structured(
        PlanProposal,
        {"items": [{"requirement_id": i, "include": inc, "reason": r} for i, inc, r in items]},
    )


PLAN_VERSIONS = get_args(Settings.model_fields["plan_prompt_version"].annotation)


@pytest.mark.parametrize("version", PLAN_VERSIONS)
def test_every_configurable_prompt_has_its_sections_and_fills_in(version):
    prompts = load_prompts(version)

    request = prompts["request"].format(request="Check fuel", count=3, library="[11] EVAL-F1")

    assert prompts.keys() == {"select", "request"}
    assert "Check fuel" in request and "[11] EVAL-F1" in request and "(3 requirements)" in request


def test_the_proposal_keeps_only_library_ids_each_once():
    model = ScriptedModel(
        script=[
            proposal(
                (11, True, "Reserve fuel."),
                (99, True, "Invented."),
                (12, True, "Fuel records."),
                (11, False, "Repeated."),
                (13, False, "Training, not fuel."),
            )
        ]
    )

    items = plan(model, "Check the fuel policy", LIBRARY)

    assert items == [
        {"requirement_id": 11, "include": True, "reason": "Reserve fuel."},
        {"requirement_id": 12, "include": True, "reason": "Fuel records."},
        {"requirement_id": 13, "include": False, "reason": "Training, not fuel."},
    ]
    [(_, messages)] = model.calls
    assert "Check the fuel policy" in messages[-1].content
    assert "[13] EVAL-T1 · Training: Hold a line check." in messages[-1].content


def test_invalid_output_twice_fails_without_retry():
    bad = Structured(PlanProposal, {"items": [{"requirement_id": "x"}]})
    model = ScriptedModel(script=[bad, bad])

    with pytest.raises(JobFailed) as excinfo:
        plan(model, "x", LIBRARY)

    assert excinfo.value.error_code == "invalid_model_output"
    assert excinfo.value.retryable is False


def test_the_job_sends_the_checked_proposal_to_the_api(monkeypatch):
    scripted = ScriptedModel(
        script=[proposal((12, True, "Fuel records."), (99, True, "Invented."))]
    )
    monkeypatch.setattr(jobs, "chat_model", lambda: scripted)
    monkeypatch.setattr(jobs, "tracing_handler", lambda: None)
    sent = []

    def put_plan(run_id, items, error_code=None):
        sent.append((run_id, items))
        return {"stored": True, "dropped_requirement_ids": []}

    monkeypatch.setattr(jobs.api, "put_plan", put_plan)
    payload = {"run_id": 4, "request_text": "Fuel records", "library": LIBRARY}

    jobs.run_job({"job_type": "plan_run", "job_id": "p-1", "payload": payload})

    assert sent == [(4, [{"requirement_id": 12, "include": True, "reason": "Fuel records."}])]
