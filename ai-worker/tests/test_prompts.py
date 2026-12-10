"""Versioned prompt files: every version has the sections the nodes use."""

import pytest

from worker.agent import prompts
from worker.agent.prompts import SECTIONS, load_prompts


def test_v1_has_every_section_and_the_opening_fills_in():
    v1 = load_prompts("assess_v1")

    assert v1.keys() == SECTIONS and all(v1.values())
    opening = v1["opening"].format(ref="R-1", topic="Fuel", text="Hold fuel.", obligations="1. A")
    assert "R-1" in opening and "Hold fuel." in opening and "1. A" in opening


def test_a_version_missing_a_section_is_refused(tmp_path, monkeypatch):
    (tmp_path / "broken.md").write_text("# notes\n\n## decompose\nSplit it.\n", encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPTS_DIR", tmp_path)

    with pytest.raises(ValueError, match="finalize"):
        load_prompts("broken")
