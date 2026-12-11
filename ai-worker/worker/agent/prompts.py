"""Versioned prompt files (ai-worker/prompts/<version>.md): one `## name` section per prompt.

The version is the file name; it is stored on every finding and sent to Langfuse, so a result can
always be traced to the exact prompt text (spec §5). M6 runs V1 and V2 side by side through
build_graph(model, prompt_version).
"""

import re
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
PROMPT_VERSION = "assess_v2"  # the default: what the assess_requirement job uses (M6)
SECTIONS = {"decompose", "investigate", "opening", "finalize"}  # agent versions (assess_*)
BASELINE_SECTIONS = {"answer", "context"}  # Simple RAG baseline versions (baseline_*), M6
PLAN_SECTIONS = {"select", "request"}  # planner versions (plan_*), M7


def is_baseline(version: str) -> bool:
    return version.startswith("baseline_")


@lru_cache
def load_prompts(version: str = PROMPT_VERSION) -> dict[str, str]:
    text = (PROMPTS_DIR / f"{version}.md").read_text(encoding="utf-8")
    # Split on "## name" headings; anything before the first one is the file's own notes
    parts = re.split(r"^## (\w+)[ \t]*$", text, flags=re.MULTILINE)
    prompts = {name: body.strip() for name, body in zip(parts[1::2], parts[2::2], strict=True)}
    if is_baseline(version):
        required = BASELINE_SECTIONS
    elif version.startswith("plan_"):
        required = PLAN_SECTIONS
    else:
        required = SECTIONS
    if missing := required - prompts.keys():
        raise ValueError(f"prompt {version} lacks the sections {sorted(missing)}")
    return prompts
