"""Helpers shared by the run, review and export tests (M7). All text invented."""

import json


def jobs(aws) -> list[dict]:
    response = aws["sqs"].receive_message(QueueUrl=aws["queue_url"], MaxNumberOfMessages=10)
    return [json.loads(m["Body"]) for m in response.get("Messages", [])]


def finding_body(chunk_id: int) -> dict:
    return {
        "obligations": [
            {
                "text": "Contingency fuel of 5%",
                "label": "covered",
                "quotes": [{"chunk_id": chunk_id, "quote": "5% of the planned trip fuel"}],
                "queries": ["contingency fuel"],
            }
        ],
        "rationale": "OM-A 2.1.b.",
        "model": "claude-opus-5-5",
        "prompt_version": "assess_v2",
    }


def plan(api, library, proposal) -> int:
    """A run whose planner proposed `proposal`: [(index into library.ids, include)]."""
    run_id = api.post("/runs", json={"request_text": "Check the fuel policy"}).json()["id"]
    items = [
        {"requirement_id": library.ids[i], "include": include, "reason": f"reason {i}"}
        for i, include in proposal
    ]
    assert api.put(f"/internal/runs/{run_id}/plan", json={"items": items}).json()["stored"]
    return run_id


def by_requirement(run: dict) -> dict[int, dict]:
    return {item["requirement_id"]: item for item in run["items"]}


def get_run(api, run_id) -> dict:
    return api.get(f"/runs/{run_id}").json()


def approved(api, library) -> tuple[int, dict[int, dict]]:
    """Planner proposed requirements 1 (included) and 2 (excluded); reviewer approved 1 and 3."""
    first, _, third = library.ids
    run_id = plan(api, library, [(0, True), (1, False)])
    run = api.post(f"/runs/{run_id}/approve", json={"requirement_ids": [first, third]}).json()
    return run_id, by_requirement(run)
