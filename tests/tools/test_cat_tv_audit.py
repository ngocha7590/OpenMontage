"""cat_tv_audit: motion filter on synthetic clips, and the overall status rules."""

import shutil
import subprocess

import pytest

from tools.analysis import cat_tv_audit as ca

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def _clip(path, src, seconds=5):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"{src}s=208x120:r=24:d={seconds}",
                    "-pix_fmt", "yuv420p", str(path)], check=True)


@needs_ffmpeg
def test_still_clip_fails_and_moving_clip_passes(tmp_path):
    still, moving = tmp_path / "still.mp4", tmp_path / "moving.mp4"
    _clip(still, "color=c=gray:")
    _clip(moving, "testsrc2=")
    rows = {r["path"]: r for r in ca.audit_clips([str(still), str(moving), str(tmp_path / "missing.mp4")])["clips"]}
    assert rows[str(still)]["status"] == "fail"
    assert rows[str(moving)]["status"] == "pass"
    assert rows[str(tmp_path / "missing.mp4")]["status"] == "fail"


def test_short_clip_is_rejected(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    short = tmp_path / "short.mp4"
    _clip(short, "testsrc2=", seconds=2)
    assert ca.audit_clips([str(short)])["clips"][0]["status"] == "fail"


def test_overall_status_never_hides_a_skipped_check():
    assert ca.overall({"a": {"status": "pass"}, "b": {"status": "skipped"}}) == "incomplete"
    assert ca.overall({"a": {"status": "pass"}, "b": {"status": "warn"}}) == "warn"
    assert ca.overall({"a": {"status": "fail"}, "b": {"status": "skipped"}}) == "fail"
    assert ca.overall({"a": {"status": "pass"}}) == "pass"
