"""cat_tv_compose: planning, input checks, and one tiny end-to-end render with real ffmpeg."""

import json
import shutil
import subprocess

import pytest

from tools.video import cat_tv_compose as cc

CLIPS = [{"path": "a.mp4", "duration": 5.0}, {"path": "b.mp4", "duration": 5.0}, {"path": "c.mp4", "duration": 4.0}]
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def test_plan_covers_the_loop_to_the_frame():
    cuts = cc.plan_cuts(CLIPS, 61.3, seed=4)
    assert sum(c["frames"] for c in cuts) == round(61.3 * cc.FPS)


def test_plan_uses_every_clip_before_repeating_and_never_twice_in_a_row():
    cuts = cc.plan_cuts(CLIPS, 40, seed=2)
    first_round = [c["source"] for c in cuts[:3]]
    assert sorted(first_round) == ["a.mp4", "b.mp4", "c.mp4"]
    assert all(a["source"] != b["source"] for a, b in zip(cuts, cuts[1:]))


def test_plan_stays_inside_each_clip():
    dur = {c["path"]: c["duration"] for c in CLIPS}
    for seed in range(20):
        for c in cc.plan_cuts(CLIPS, 120, seed=seed):
            assert c["in_seconds"] >= cc.EDGE - 1e-6
            assert c["out_seconds"] <= dur[c["source"]] - cc.EDGE + 1e-3
            assert c["frames"] >= cc.FPS // 2


def test_plan_rejects_empty_and_too_short():
    with pytest.raises(ValueError):
        cc.plan_cuts([], 30)
    with pytest.raises(ValueError):
        cc.plan_cuts([{"path": "x.mp4", "duration": 0.5}], 30)


def test_limits_are_enforced(tmp_path):
    t = cc.CatTvCompose()
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    assert "loop_seconds must be" in t.execute({"clips": [{"path": str(f)}], "loop_seconds": 60, "plan_only": True}).error
    assert "limit" in t.execute({"clips": [{"path": str(f)}], "loop_seconds": 1200, "total_seconds": 7200,
                                 "plan_only": True}).error
    assert "sound_path is required" in t.execute({"clips": [{"path": str(f)}], "loop_seconds": 900,
                                                  "output_path": str(tmp_path / "o.mp4")}).error


def _make_clip(path, color, seconds=3):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=s=320x180:r=24:d={seconds},hue=h={color}", "-pix_fmt", "yuv420p", str(path)], check=True)


@needs_ffmpeg
def test_end_to_end_loop_and_repeat(tmp_path):
    clips = []
    for i, hue in enumerate((0, 90, 180)):
        p = tmp_path / f"c{i}.mp4"
        _make_clip(p, hue)
        clips.append({"path": str(p)})
    bed = tmp_path / "bed.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=12:c=pink:a=0.2", "-ar", "48000",
                    str(bed)], check=True)
    out = tmp_path / "final.mp4"
    r = cc.CatTvCompose().execute({"clips": clips, "sound_path": str(bed), "loop_seconds": 30, "total_seconds": 90,
                                   "sample": True, "output_path": str(out), "interpolation": "none", "workers": 2})
    assert r.success, r.error
    assert r.data["repeat"] == 3 and r.data["resolution"] == "1920x1080" and r.data["fps"] == 60
    assert abs(r.data["loop_duration_seconds"] - 30) < 0.2
    assert abs(r.data["duration_seconds"] - 90) < 0.5
    v = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                   "stream=width,height,r_frame_rate", "-of", "json", str(out)],
                                  capture_output=True, check=True).stdout)["streams"][0]
    assert (v["width"], v["height"], v["r_frame_rate"]) == (1920, 1080, "60/1")
    assert (tmp_path / "loop.mp4").is_file() and (tmp_path / "final.mp4.cattv.json").is_file()
