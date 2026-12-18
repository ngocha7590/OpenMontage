"""audio-story pipeline manifest, skills and routing."""

from pathlib import Path

from lib.checkpoint import _stage_requires_approval, get_pipeline_stages
from lib.pipeline_loader import load_pipeline
from tools.tool_registry import registry

REPO = Path(__file__).resolve().parents[2]


def test_stages_and_gates():
    m = load_pipeline("audio-story")
    names = [s["name"] for s in m["stages"]]
    assert names == ["idea", "script", "assets", "edit", "compose", "audit", "publish"]
    assert get_pipeline_stages("audio-story") == names
    assert {n: _stage_requires_approval("audio-story", n) for n in names} == {
        "idea": True, "script": True, "assets": True, "edit": False, "compose": False, "audit": False, "publish": True}


def test_sample_is_part_of_the_first_gate():
    idea = load_pipeline("audio-story")["stages"][0]
    assert [s["name"] for s in idea["sub_stages"]] == ["sample"]
    assert "audio_story_compose" in idea["tools_available"]


def test_audit_runs_on_the_voice_and_on_the_render():
    stages = {s["name"]: s for s in load_pipeline("audio-story")["stages"]}
    assert "audio_story_audit" in stages["assets"]["required_tools"]
    assert stages["audit"]["produces"] == ["final_review"]
    assert "final_review" in stages["publish"]["required_artifacts_in"]


def test_skills_exist_and_tools_are_registered():
    m = load_pipeline("audio-story")
    for skill in m["required_skills"] + [s["skill"] for s in m["stages"]]:
        assert (REPO / "skills" / f"{skill}.md").is_file(), skill
    registry.discover()
    for stage in m["stages"]:
        for tool in stage.get("tools_available", []):
            assert registry.get(tool) is not None, tool


def test_routed_in_agent_guide():
    guide = (REPO / "AGENT_GUIDE.md").read_text(encoding="utf-8")
    assert "| `audio-story` |" in guide
