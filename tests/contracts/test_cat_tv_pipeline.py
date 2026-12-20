"""cat-tv pipeline manifest, skills and routing."""

from pathlib import Path

from lib.checkpoint import _stage_requires_approval, get_pipeline_stages
from lib.pipeline_loader import load_pipeline
from tools.tool_registry import registry

REPO = Path(__file__).resolve().parents[2]
STAGES = ["idea", "script", "assets", "edit", "compose", "audit", "publish"]


def test_stages_and_gates():
    m = load_pipeline("cat-tv")
    assert [s["name"] for s in m["stages"]] == STAGES
    assert get_pipeline_stages("cat-tv") == STAGES
    assert {n: _stage_requires_approval("cat-tv", n) for n in STAGES} == {
        "idea": True, "script": True, "assets": True, "edit": False, "compose": False, "audit": False, "publish": True}


def test_sample_is_part_of_the_first_gate():
    idea = load_pipeline("cat-tv")["stages"][0]
    assert [s["name"] for s in idea["sub_stages"]] == ["sample"]
    assert {"cat_tv_clipgen", "cat_tv_compose", "cat_tv_audit"} <= set(idea["tools_available"])


def test_clips_are_audited_before_composing_and_the_render_after():
    stages = {s["name"]: s for s in load_pipeline("cat-tv")["stages"]}
    assert {"cat_tv_clipgen", "cat_tv_audit"} <= set(stages["assets"]["required_tools"])
    assert stages["edit"]["required_tools"] == ["cat_tv_compose"]
    assert stages["audit"]["produces"] == ["final_review"]
    assert "final_review" in stages["publish"]["required_artifacts_in"]


def test_skills_exist_and_tools_are_registered():
    m = load_pipeline("cat-tv")
    for skill in m["required_skills"] + [s["skill"] for s in m["stages"]]:
        assert (REPO / "skills" / f"{skill}.md").is_file(), skill
    registry.discover()
    for stage in m["stages"]:
        for tool in stage.get("tools_available", []) + stage.get("required_tools", []):
            assert registry.get(tool) is not None, tool


def test_routed_in_agent_guide():
    assert "| `cat-tv` |" in (REPO / "AGENT_GUIDE.md").read_text(encoding="utf-8")
