"""audio_story_compose: planning, text block, and one tiny end-to-end render."""

import json
import shutil
import subprocess

import pytest

from tools.video import audio_story_compose as sc

CLIPS = [{"path": "a.mp4", "duration": 12.0}, {"path": "b.mp4", "duration": 6.0}, {"path": "c.mp4", "duration": 20.0}]


def test_plan_covers_total_to_the_frame_in_clip_order():
    cuts = sc.plan_cuts(CLIPS, 61.3, 3, 5, seed=4)
    assert sum(c["frames"] for c in cuts) == round(61.3 * sc.FPS)
    assert [c["source"] for c in cuts[:4]] == ["a.mp4", "b.mp4", "c.mp4", "a.mp4"]
    assert all(a["source"] != b["source"] for a, b in zip(cuts, cuts[1:]))


def test_plan_stays_inside_each_clip_and_respects_segment_length():
    dur = {c["path"]: c["duration"] for c in CLIPS}
    for seed in range(20):
        cuts = sc.plan_cuts(CLIPS, 300, 3, 5, seed=seed)
        for c in cuts:
            assert c["in_seconds"] >= sc.EDGE - 1e-6
            assert c["out_seconds"] <= dur[c["source"]] - sc.EDGE + 1e-3
        assert all(c["frames"] >= 3 * sc.FPS for c in cuts[:-1])


def test_reused_clip_continues_instead_of_repeating_frames():
    a = [c for c in sc.plan_cuts(CLIPS, 40, 3, 4, seed=2) if c["source"] == "c.mp4"]
    assert a[1]["in_seconds"] == pytest.approx(a[0]["out_seconds"], abs=0.002)


def test_too_short_clip_and_bad_lengths_are_rejected():
    with pytest.raises(ValueError, match="too short"):
        sc.plan_cuts([{"path": "x.mp4", "duration": 0.9}], 10)
    with pytest.raises(ValueError):
        sc.plan_cuts(CLIPS, 10, 5, 3)


def test_text_shrinks_to_fit_vietnamese_line(tmp_path):
    short = sc.render_text_png(["Mắc Cỡ Audio 2.0"], tmp_path / "a.png")
    long = sc.render_text_png(["Nghe đầy đủ trọn bộ tại kênh YouTube mới của Tiệm"], tmp_path / "b.png")
    assert short["size"] == 66 and long["size"] < 66
    assert long["max_width"] <= sc.TEXT_MAX_W and not long["overflow"]


def test_missing_files_are_reported():
    r = sc.AudioStoryCompose().execute({"narration_parts": ["/nope.wav"], "clips": [{"path": "/no.mp4"}],
                                        "plan_only": True})
    assert not r.success and "/nope.wav" in r.error


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_music_level_does_not_depend_on_how_loud_the_track_is(tmp_path):
    def tone(name, freq, vol):
        p = tmp_path / name
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency={freq}:duration=4:sample_rate=48000,volume={vol}dB", str(p)], check=True)
        return p

    voice = tone("v.wav", 440, 0)
    loud = sc.mix_audio(voice, tmp_path / "a.m4a", 4.0, str(tone("loud.wav", 220, 0)), 16, -14)
    quiet = sc.mix_audio(voice, tmp_path / "b.m4a", 4.0, str(tone("quiet.wav", 220, -15)), 16, -14)
    assert quiet - loud == pytest.approx(15, abs=0.5)
    assert sc.mix_audio(voice, tmp_path / "c.m4a", 4.0, None, 16, -14) is None


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_plan_then_render(tmp_path):
    def ff(*a):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)

    parts, clips = [], []
    for i in range(2):
        p = tmp_path / f"n{i}.wav"
        ff("-f", "lavfi", "-i", f"sine=frequency={300 + 200 * i}:duration=1.0:sample_rate=24000", str(p))
        parts.append(str(p))
    bt601 = ["-colorspace", "smpte170m", "-color_primaries", "smpte170m", "-color_trc", "smpte170m"]
    for i, (size, tags) in enumerate((("320x180", []), ("180x320", bt601))):
        p = tmp_path / f"c{i}.mp4"
        ff("-f", "lavfi", "-i", f"testsrc2=size={size}:rate=25:duration=3", "-pix_fmt", "yuv420p", *tags, str(p))
        clips.append({"path": str(p), "focus_x": 0.9})
    music = tmp_path / "m.wav"
    ff("-f", "lavfi", "-i", "sine=frequency=110:duration=1", str(music))

    tool = sc.AudioStoryCompose()
    plan = tool.execute({"narration_parts": parts, "clips": clips, "plan_only": True, "segment_min": 1,
                         "segment_max": 1.5})
    assert plan.success, plan.error
    assert plan.data["total_duration_seconds"] == pytest.approx(1 + 0.35 + 1 + 0.8, abs=0.02)
    assert plan.data["narration"][1]["start_seconds"] == pytest.approx(1.35, abs=0.01)

    out = tmp_path / "out.mp4"
    r = tool.execute({"narration_parts": parts, "cuts": plan.data["cuts"], "fixed_text": ["Nghe đầy đủ"],
                      "music_path": str(music), "output_path": str(out)})
    assert r.success, r.error
    info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(out)],
                                     capture_output=True, text=True, check=True).stdout)["streams"]
    v = next(s for s in info if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1080, 1920)
    assert float(v["duration"]) == pytest.approx(3.15, abs=0.08)
    assert any(s["codec_type"] == "audio" for s in info)

    # mixed source colour tags must not survive into the joined stream
    tags = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                           "frame=color_range,color_space,color_primaries,color_transfer", "-of", "csv=p=0", str(out)],
                          capture_output=True, text=True, check=True).stdout.split()
    assert {t.strip(",") for t in tags} == {"tv,bt709,bt709,bt709"}

    stale = tool.execute({"narration_parts": parts[:1], "cuts": plan.data["cuts"], "output_path": str(out)})
    assert not stale.success and "plan again" in stale.error


def test_cards_interrupt_the_footage_and_keep_the_total():
    cuts = sc.plan_cuts(CLIPS, 60, 3, 5, seed=1, cards=[{"path": "k2.png", "start": 30.1, "seconds": 5},
                                                        {"path": "k1.png", "start": 0, "seconds": 5}])
    assert sum(c["frames"] for c in cuts) == 60 * sc.FPS
    assert [c["source"] for c in cuts if c.get("still")] == ["k1.png", "k2.png"] and cuts[0]["still"]
    before = sum(c["frames"] for c in cuts[:[c["source"] for c in cuts].index("k2.png")])
    assert before == round(30.1 * sc.FPS)
    with pytest.raises(ValueError, match="overlaps"):
        sc.plan_cuts(CLIPS, 60, cards=[{"path": "a", "start": 0, "seconds": 5}, {"path": "b", "start": 3, "seconds": 5}])


def test_footage_not_seen_yet_is_used_before_anything_repeats():
    cuts = sc.plan_cuts([{"path": "a", "duration": 12.0}, {"path": "b", "duration": 12.0}], 40, 4, 7, seed=3)
    seen = {}
    for c in cuts[:4]:                                 # 11.4 s each: two visits fit without a repeat
        assert all(c["in_seconds"] >= y - 1e-3 or c["out_seconds"] <= x + 1e-3 for x, y in seen.get(c["source"], []))
        seen.setdefault(c["source"], []).append((c["in_seconds"], c["out_seconds"]))


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_landscape_render_with_chapter_card(tmp_path):
    from PIL import Image

    def ff(*a):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *a], check=True)

    parts = []
    for i in range(2):
        ff("-f", "lavfi", "-i", f"sine=frequency={300 + 200 * i}:duration=1.2:sample_rate=24000", str(tmp_path / f"n{i}.wav"))
        parts.append(str(tmp_path / f"n{i}.wav"))
    ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=4", "-pix_fmt", "yuv420p", str(tmp_path / "c.mp4"))
    Image.new("RGB", (320, 180), "#a04020").save(tmp_path / "k.png")
    out = tmp_path / "o.mp4"
    job = {"narration_parts": parts, "aspect": "16:9", "card_seconds": 1, "fixed_text": ["Kênh"], "text_size": 40,
           "text_align": "right", "text_y": 0.05, "segment_min": 1, "segment_max": 2, "output_path": str(out),
           "clips": [{"path": str(tmp_path / "c.mp4")}],
           "cards": [{"path": str(tmp_path / "k.png"), "before_part": i, "pause": 0.6} for i in (0, 1)]}
    r = sc.AudioStoryCompose().execute(job)
    assert r.success, r.error
    assert [n["start_seconds"] for n in r.data["narration"]] == pytest.approx([0.6, 2.4], abs=0.01)
    v = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_streams", "-of", "json", str(out)],
                                  capture_output=True, text=True, check=True).stdout)["streams"][0]
    assert (v["width"], v["height"]) == (1920, 1080)
    assert float(v["duration"]) == pytest.approx(r.data["total_duration_seconds"], abs=0.08)
