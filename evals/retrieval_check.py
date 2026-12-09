"""M3 retrieval check: does hybrid search find the expected section in the top 5?

Reads a JSON list of {"query", "expected"} ("expected" = manual + section path, e.g.
"OM-A 2.1.a"), calls POST /internal/search for each query and prints the rank at which the
expected section first appears (a result at, above or below the expected path counts: a chunk
of 2.1.a contains 2.1.a.i). Prints hit@5 and the mean reciprocal rank (MRR).

Query sets: evals/datasets/retrieval_synthetic.json (committed, for the synthetic manuals of
evals/synthetic_manuals.py); the real-corpus queries stay in data/ (git-ignored), and only their
numbers are recorded (decisions D8).

Usage (from the repo root; httpx2 comes with the worker's environment):
  API_BASE_URL=http://localhost:8000 SERVICE_TOKEN=local-dev-service-token \\
    uv run --project ai-worker python evals/retrieval_check.py \\
    evals/datasets/retrieval_synthetic.json
"""

import json
import os
import sys

import httpx2

TOP_K = 5


def matches(result: dict, expected: str) -> bool:
    manual, path = expected.split(" ", 1)
    found = result["section_path"]
    same_manual = (result["doc_type"] or "").upper() == manual.upper()
    related = found == path or found.startswith(f"{path}.") or path.startswith(f"{found}.")
    return same_manual and related


def main() -> None:
    cases = json.loads(open(sys.argv[1], encoding="utf-8").read())
    client = httpx2.Client(
        base_url=os.environ.get("API_BASE_URL", "http://localhost:8000"),
        headers={"Authorization": f"Bearer {os.environ['SERVICE_TOKEN']}"},
        timeout=30,
    )
    hits, reciprocal = 0, 0.0
    for case in cases:
        response = client.post("/internal/search", json={"query": case["query"], "top_k": TOP_K})
        response.raise_for_status()
        results = response.json()["results"]
        rank = next(
            (n for n, r in enumerate(results, start=1) if matches(r, case["expected"])), None
        )
        hits += rank is not None
        reciprocal += 1 / rank if rank else 0.0
        top = results[0] if results else {}
        print(
            f"{'HIT ' if rank else 'MISS'} rank={rank or '-':>2}  expected={case['expected']:<14} "
            f"top={top.get('doc_type')} {top.get('section_path')}  query={case['query']}"
        )
    print(f"\nhit@{TOP_K}: {hits}/{len(cases)}   MRR: {reciprocal / len(cases):.2f}")


if __name__ == "__main__":
    main()
