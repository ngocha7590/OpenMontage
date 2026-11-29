"""Tests for tools/graphics/thumbnail_compose.py (HTML/CSS + headless Chromium).

Rendering uses font_source="local" so Chromium never reaches the network.
"""

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image, ImageDraw, ImageFont

from tools.graphics.thumbnail_compose import (
    BUNDLED_FONT,
    LOGO_POSITIONS,
    ThumbnailCompose,
    default_watermark_box,
)
from tools.base_tool import ToolStatus
from tools.tool_registry import ToolRegistry

pytestmark = pytest.mark.skipif(ThumbnailCompose().get_status() != ToolStatus.AVAILABLE,
                                reason="no headless Chromium available")

HEADLINE = [{"text": "Đời bị"}, {"text": "đánh cắp?", "accent": True}]
PALETTE = {"text": "#FFFFFF", "accent": "#FFC21A"}


def _bg(path, size=(1600, 900), color=(60, 90, 140)):
    img = Image.new("RGB", size, color)
    ImageDraw.Draw(img).ellipse((size[0] // 2, size[1] // 8, size[0] - 60, size[1] - 60), fill=(226, 107, 90))
    img.save(path)
    return str(path)


def _logo(path, color=(0, 200, 0, 255)):
    Image.new("RGBA", (256, 256), color).save(path)
    return str(path)


def _run(tmp_path, name="t.png", **kw):
    spec = {"background": _bg(tmp_path / "bg.png"), "headline": HEADLINE, "palette": PALETTE,
            "font_source": "local", "output_path": str(tmp_path / name)}
    spec.update(kw)
    r = ThumbnailCompose().execute(spec)
    assert r.success, r.error
    return r.data


@pytest.mark.parametrize("aspect,size,small", [("16:9", (1280, 720), (168, 94)),
                                               ("9:16", (1080, 1920), (106, 188))])
def test_renders_both_aspects_with_small_copy(tmp_path, aspect, size, small):
    d = _run(tmp_path, aspect=aspect, layout="bottom" if aspect == "9:16" else "left",
             background=_bg(tmp_path / "big.png", (2400, 2400)))
    with Image.open(d["path"]) as im:
        assert im.size == size
    assert d["small_path"].endswith("t_small.png")
    with Image.open(d["small_path"]) as im:
        assert im.size == small
    assert d["bytes"] < 2 * 1024 * 1024
    assert d["warnings"] == [], d["warnings"]
    assert d["font"] == "bundled"
    lines = [r for r in d["text_rects"] if "line" in r["cls"]]
    assert len(lines) == 2
    # uppercase text: line-height >= 1.25 so stacked diacritics never touch
    for r in lines:
        assert (r["y1"] - r["y0"]) / r["fs"] >= 1.25 - 0.02


@pytest.mark.parametrize("layout", ["left", "right", "bottom", "center"])
def test_layouts_keep_text_out_of_overlay_zones(tmp_path, layout):
    d = _run(tmp_path, layout=layout, kicker="Marvel")
    assert not [w for w in d["warnings"] if w.startswith("text_in_safe_zone")], d["warnings"]


def test_vertical_text_stays_in_band(tmp_path):
    d = _run(tmp_path, aspect="9:16", layout="center",
             headline=[{"text": "Một"}, {"text": "hai ba", "accent": True}, {"text": "bốn"}])
    for r in d["text_rects"]:
        assert 0.15 * 1920 <= r["y0"] and r["y1"] <= 0.85 * 1920


@pytest.mark.parametrize("position", LOGO_POSITIONS)
def test_logo_in_each_corner(tmp_path, position):
    d = _run(tmp_path, logo={"path": _logo(tmp_path / "logo.png"), "position": position})
    x, y, w, h = d["logo"]["rect"]
    assert w == round(0.09 * 720)
    margin = round(0.03 * 720)
    assert (x == margin) == position.endswith("left")
    assert (y == margin) == position.startswith("top")
    # the logo pixels are really there: sample its centre
    with Image.open(d["path"]) as im:
        r, g, b = im.convert("RGB").getpixel((x + w // 2, y + h // 2))
    assert g > 150 and r < 80 and b < 80
    # and the headline never overlaps it
    for t in d["text_rects"]:
        assert not (t["x0"] < x + w and x < t["x1"] and t["y0"] < y + h and y < t["y1"])


def test_cover_watermark_hides_gemini_mark(tmp_path):
    # fake Gemini output: 1376x768 with a grey "✦" blob where Gemini puts it
    bg = Image.new("RGB", (1376, 768), (10, 10, 12))
    ImageDraw.Draw(bg).ellipse((1233, 624, 1279, 672), fill=(128, 128, 128))
    bg.save(tmp_path / "gemini.png")
    d = _run(tmp_path, background=str(tmp_path / "gemini.png"),
             logo={"path": _logo(tmp_path / "logo.png"), "position": "top-left"},
             cover_watermark={"enabled": True})
    cov = d["cover_watermark"]
    assert cov["applied"]
    x, y, w, h = cov["box_px"]
    with Image.open(d["path"]) as im:
        im = im.convert("RGB")
        # the mark centre (1256, 648 on the source) maps inside the plate and is now logo green
        cx, cy = x + w // 2, y + h // 2
        r, g, b = im.getpixel((cx, cy))
        assert g > 150 and r < 80
        # no grey mark pixels left anywhere in the plate area
        grey = sum(1 for px in range(x, x + w) for py in range(y, y + h)
                   if all(120 <= c <= 136 for c in im.getpixel((px, py))))
        assert grey == 0
    assert d["logo"]["position"] == "top-left"


def test_default_watermark_box_matches_measurement():
    box = default_watermark_box(1376, 768)
    cx = (box["x"] + box["w"] / 2) * 1376
    cy = (box["y"] + box["h"] / 2) * 768
    assert abs(cx - 1256) < 3 and abs(cy - 648) < 3
    assert abs(box["w"] - 0.07) < 0.005


def test_cover_watermark_without_logo_is_refused(tmp_path):
    r = ThumbnailCompose().execute({
        "background": _bg(tmp_path / "bg.png"), "headline": HEADLINE, "font_source": "local",
        "cover_watermark": {"enabled": True}, "output_path": str(tmp_path / "x.png")})
    assert not r.success and "never crop or erase" in r.error


def test_nine_word_headline_warns(tmp_path):
    d = _run(tmp_path, headline=[{"text": "Một hai ba bốn năm"}, {"text": "sáu bảy tám chín"}])
    assert any(w.startswith("headline_too_long") for w in d["warnings"])


def test_small_background_warns(tmp_path):
    d = _run(tmp_path, background=_bg(tmp_path / "small.png", (640, 360)))
    assert any(w.startswith("background_upscaled") for w in d["warnings"])


def test_background_crop_removes_letterbox(tmp_path):
    img = Image.new("RGB", (1920, 1080), (0, 0, 0))
    ImageDraw.Draw(img).rectangle((0, 130, 1919, 949), fill=(200, 40, 40))
    img.save(tmp_path / "lb.png")
    d = _run(tmp_path, background=str(tmp_path / "lb.png"), headline=[{"text": "Hi"}], scrim=False,
             background_crop={"x": 0, "y": 130 / 1080, "w": 1, "h": 820 / 1080}, layout="center")
    with Image.open(d["path"]) as im:
        for pt in [(640, 2), (640, 717), (5, 360)]:
            r, g, b = im.convert("RGB").getpixel(pt)
            assert r > 150 and g < 90, (pt, (r, g, b))


def test_bad_inputs(tmp_path):
    tool = ThumbnailCompose()
    base = {"background": _bg(tmp_path / "bg.png"), "headline": HEADLINE, "output_path": str(tmp_path / "o.png")}
    assert not tool.execute({**base, "background": str(tmp_path / "nope.png")}).success
    assert not tool.execute({**base, "aspect": "4:3"}).success
    assert not tool.execute({**base, "headline": [{"text": "a"}] * 4}).success
    assert not tool.execute({**base, "logo": {"path": str(tmp_path / "nope.png")}}).success


def test_bundled_font_has_vietnamese_glyphs():
    assert BUNDLED_FONT.is_file() and (BUNDLED_FONT.parent / "OFL.txt").is_file()
    font = ImageFont.truetype(str(BUNDLED_FONT), 80)
    for ch in set("ĐỜI BỊ ĐÁNH CẮP? XUYÊN ĐÁY BIỂN HẠT DƯ LÀ BẠN ỹ ữ ặ ợ") - {" "}:
        assert font.getmask(ch).getbbox() is not None, ch


def test_registry_discovers_tool():
    reg = ToolRegistry()
    reg.discover()
    tool = reg.get("thumbnail_compose")
    assert tool is not None and tool.__class__.__module__ == "tools.graphics.thumbnail_compose"
