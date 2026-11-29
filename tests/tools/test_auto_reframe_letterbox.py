"""Letterbox detection + crop before 9:16 reframe (OM-2)."""

from __future__ import annotations

import json
import shutil
import subprocess

import numpy as np
import pytest

from tools.video import _content_reframe as cr
from tools.video.auto_reframe import AutoReframe

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required"
)

W, H, BAR = 640, 360, 48  # 48 px bars = 13.3 % each side


# ------------------------------------------------------------------ pure logic
def test_parse_cropdetect_takes_last_valid_and_skips_black_frames():
    log = (
        "[Parsed_cropdetect_0] x1:0 x2:639 y1:50 y2:309 w:640 h:260 x:0 y:50 crop=640:260:0:50\n"
        "[Parsed_cropdetect_0] crop=-624:-344:632:352\n"  # all-black frame
        "[Parsed_cropdetect_0] x1:0 x2:639 y1:48 y2:311 w:640 h:264 x:0 y:48 crop=640:264:0:48\n"
        "[Parsed_cropdetect_0] crop=-624:-344:632:352\n"
    )
    assert cr.parse_cropdetect(log) == (640, 264, 0, 48)
    assert cr.parse_cropdetect("no crop lines") is None
    two = ("[cropdetect@v @ 0x1] crop=960:820:0:130\n"
           "[cropdetect@h @ 0x2] crop=1920:540:0:0\n")
    assert cr.parse_cropdetect(two, "v") == (960, 820, 0, 130)
    assert cr.parse_cropdetect(two, "h") == (1920, 540, 0, 0)


def test_letterbox_box_median_even_and_threshold():
    samples = [(1920, 820, 0, 130), (1920, 820, 0, 130), (1920, 900, 0, 90), None, (1920, 821, 0, 129)]
    box = cr.letterbox_box(samples, 1920, 1080)
    assert box == {"x": 0, "y": 128, "w": 1920, "h": 822, "top": 128, "bottom": 130, "left": 0, "right": 0}
    assert all(box[k] % 2 == 0 for k in ("x", "y", "w", "h"))


def test_letterbox_box_ignores_small_bars_and_dark_footage():
    # 2 % bars -> below the 4 % threshold -> no crop
    assert cr.letterbox_box([(1920, 1036, 0, 22)] * 3, 1920, 1080) is None
    # only the top bar is big enough -> only the top is cut
    box = cr.letterbox_box([(1920, 1000, 0, 70)] * 3, 1920, 1080)
    assert box["top"] == 70 and box["bottom"] == 0 and box["h"] == 1010
    # keeping < 50 % of the height = dark footage, not a letterbox
    assert cr.letterbox_box([(1920, 400, 0, 340)] * 3, 1920, 1080) is None
    assert cr.letterbox_box([None, None], 1920, 1080) is None


def test_filter_graph_applies_pre_crop_first():
    d = [{"strategy": "crop", "crop_x": 10, "start": 0.0, "end": 1.0}]
    g = cr.build_filter_graph(d, 148, 264, 180, 320, 1.0, 0.5, W, pre_crop={"x": 0, "y": 48, "w": W, "h": 264})
    assert g.startswith("[0:v]crop=640:264:0:48[in0]")
    d2 = d + [{"strategy": "fit_blur", "start": 1.0, "end": 2.0}]
    g2 = cr.build_filter_graph(d2, 148, 264, 180, 320, 1.0, 0.5, W, pre_crop={"x": 0, "y": 48, "w": W, "h": 264})
    assert g2.startswith("[0:v]crop=640:264:0:48,split=2[in0][in1]")
    assert cr.build_filter_graph(d, 148, 264, 180, 320, 1.0, 0.5, W).startswith("[0:v]null[in0]")


def test_faces_are_reexpressed_in_the_kept_region():
    faces = [{"timestamp_seconds": 0.0, "bbox": {"x": 0.5, "y": 0.5, "width": 0.1, "height": 0.2}}]
    box = {"x": 0, "y": 48, "w": W, "h": 264}
    out = AutoReframe._faces_in_box(faces, W, H, box)
    b = out[0]["bbox"]
    assert b["x"] == pytest.approx(0.5)
    assert b["y"] == pytest.approx((0.5 * H - 48) / 264)
    assert b["height"] == pytest.approx(0.2 * H / 264)


# ------------------------------------------------------------- real ffmpeg
def _make(path, letterbox: bool):
    if letterbox:
        # picture 640x264 padded to 640x360 with black bars, a small "channel logo" in the top bar
        vf = (f"pad={W}:{H}:0:{BAR}:black,"
              "drawbox=x=580:y=10:w=40:h=24:color=white:t=fill")
        src = f"testsrc2=size={W}x{H - 2 * BAR}:rate=10:duration=3"
    else:
        vf = "null"
        src = f"testsrc2=size={W}x{H}:rate=10:duration=3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-vf", vf,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True, capture_output=True)
    return path


def _row_luma(path, t=1.5):
    """Mean luma per row of one gray frame of the output."""
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height", "-of", "json", str(path)], check=True, capture_output=True, text=True)
    s = json.loads(p.stdout)["streams"][0]
    w, h = int(s["width"]), int(s["height"])
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(h, w).mean(axis=1)


@needs_ffmpeg
def test_detects_letterbox_on_synthetic_video(tmp_path):
    src = _make(tmp_path / "lb.mp4", letterbox=True)
    rep = cr.detect_letterbox(str(src), 3.0, W, H)
    assert rep["applied"] is True
    assert rep["crop_px"] == {"x": 0, "y": BAR, "w": W, "h": H - 2 * BAR}
    assert rep["crop_rel"]["y"] == pytest.approx(BAR / H, abs=1e-3)
    assert rep["ffmpeg_crop"] == f"crop={W}:{H - 2 * BAR}:0:{BAR}"


@needs_ffmpeg
def test_no_letterbox_no_crop(tmp_path):
    src = _make(tmp_path / "full.mp4", letterbox=False)
    rep = cr.detect_letterbox(str(src), 3.0, W, H)
    assert rep["applied"] is False and "crop_px" not in rep
    out = tmp_path / "full_9x16.mp4"
    res = AutoReframe().execute({"input_path": str(src), "output_path": str(out), "strategy": "center",
                                 "target_width": 180, "target_height": 320})
    assert res.success, res.error
    assert res.data["letterbox"]["applied"] is False
    assert res.data["crop_resolution"] == "202x360"


@needs_ffmpeg
@pytest.mark.parametrize("strategy", ["center", "content_aware", "fit_blur"])
def test_reframe_output_has_no_black_bars(tmp_path, strategy):
    src = _make(tmp_path / "lb.mp4", letterbox=True)
    out = tmp_path / f"lb_{strategy}.mp4"
    res = AutoReframe().execute({"input_path": str(src), "output_path": str(out), "strategy": strategy,
                                 "target_width": 180, "target_height": 320})
    assert res.success, res.error
    assert res.data["letterbox"]["applied"] is True
    assert res.data["letterbox"]["crop_px"]["y"] == BAR
    assert res.data["source_resolution"] == f"{W}x{H}"
    rows = _row_luma(out)
    assert rows.shape[0] == 320
    if strategy == "center":
        # crop window is taken inside the kept 640x264 region -> picture fills top and bottom rows
        assert res.data["crop_resolution"] == "148x264"
        assert rows[:8].mean() > 30 and rows[-8:].mean() > 30
    else:
        report = json.loads(out.with_suffix(".reframe.json").read_text())
        assert report["letterbox"]["applied"] is True
    # no row of the output is pure black anywhere (bars would be ~16)
    assert rows.min() > 20


@needs_ffmpeg
def test_letterbox_off_keeps_full_frame(tmp_path):
    src = _make(tmp_path / "lb.mp4", letterbox=True)
    out = tmp_path / "lb_off.mp4"
    res = AutoReframe().execute({"input_path": str(src), "output_path": str(out), "strategy": "center",
                                 "target_width": 180, "target_height": 320, "letterbox": "off"})
    assert res.success, res.error
    assert res.data["letterbox"]["applied"] is False
    rows = _row_luma(out)
    assert rows[:20].mean() < 24  # bars still there
