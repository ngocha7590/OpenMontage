"""Rule-based video thumbnail: background image + HTML/CSS headline, shot by Chromium.

The background is a real frame or an AI image with no text. The headline, the
optional kicker and the brand logo are laid out in HTML/CSS (Be Vietnam Pro,
stroke + shadow, full Vietnamese diacritics) and screenshotted with headless
Chromium (Playwright, or a Chromium CLI as fallback). Never ask an image model
to draw the text.

Rules come from ``skills/creative/thumbnail-design.md``:
- 16:9 -> 1280x720, 9:16 -> 1080x1920;
- text stays out of YouTube overlay zones (bottom-right duration badge, bottom
  progress bar, top-right hover icons); on 9:16 it stays within 15-85 % height;
- uppercase line-height >= 1.25 so stacked diacritics never touch;
- a ``<out>_small.png`` (168x94 / 106x188) is written for the small-size check.
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
from html import escape
from pathlib import Path
from typing import Any

from tools.base_tool import (
    BaseTool,
    Determinism,
    ExecutionMode,
    ResourceProfile,
    ToolResult,
    ToolRuntime,
    ToolStability,
    ToolStatus,
    ToolTier,
)

# Shared with tools/video/shorts_layout.py (SIL OFL, full Vietnamese diacritics).
FONT_DIR = Path(__file__).resolve().parents[1] / "publishers" / "fonts"
BUNDLED_FONT = FONT_DIR / "BeVietnamPro-ExtraBold.ttf"
GOOGLE_FONTS_CSS = "https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro:wght@800;900&display=swap"

SIZES = {"16:9": (1280, 720), "9:16": (1080, 1920)}
SMALL_SIZES = {"16:9": (168, 94), "9:16": (106, 188)}
LAYOUTS = ("left", "right", "bottom", "center")
LOGO_POSITIONS = ("top-left", "top-right", "bottom-left", "bottom-right")
MAX_BYTES = 2 * 1024 * 1024
MAX_HEADLINE_WORDS = 7
MIN_BG_RATIO = 0.6

# YouTube overlay zones on 16:9, as fractions (x0, y0, x1, y1).
OVERLAY_ZONES_16x9 = {
    "bottom_right_duration": (0.82, 0.86, 1.0, 1.0),
    "bottom_edge_progress": (0.0, 0.95, 1.0, 1.0),
    "top_right_hover_icons": (0.88, 0.0, 1.0, 0.30),
}
# 9:16: text must stay inside this vertical band.
VERTICAL_BAND_9x16 = (0.15, 0.85)

# Text box per layout, as fractions (x0, y0, x1, y1). Chosen to stay clear of
# the zones above by construction; the rendered text is still measured.
TEXT_BOXES = {
    "16:9": {
        "left": (0.05, 0.08, 0.62, 0.84),
        "right": (0.38, 0.12, 0.86, 0.84),
        "bottom": (0.05, 0.46, 0.80, 0.84),
        "center": (0.12, 0.14, 0.86, 0.84),
    },
    "9:16": {
        "left": (0.07, 0.16, 0.93, 0.84),
        "right": (0.07, 0.16, 0.93, 0.84),
        "bottom": (0.07, 0.48, 0.93, 0.82),
        "center": (0.07, 0.16, 0.93, 0.84),
    },
}
START_FONT = {"16:9": 112, "9:16": 160}
MIN_FONT = {"16:9": 52, "9:16": 72}
SMALL_TEXT_PX = {"16:9": 60, "9:16": 72}

# Gemini web marks its images with a ✦ at a fixed offset from the bottom-right
# corner. Measured on 1376x768 outputs (2026-11-28): 46x48 px glyph centred at
# (1256, 648), i.e. 120 px (0.156 x short side) in from the right and bottom
# edges. The default cover box is 0.125 x short side square around it.
GEMINI_MARK_OFFSET = 0.156
GEMINI_MARK_BOX = 0.125


def default_watermark_box(bg_w: int, bg_h: int) -> dict[str, float]:
    """Relative box (on the original background) around the Gemini ✦."""
    s = min(bg_w, bg_h)
    cx, cy = bg_w - GEMINI_MARK_OFFSET * s, bg_h - GEMINI_MARK_OFFSET * s
    side = GEMINI_MARK_BOX * s
    return {"x": (cx - side / 2) / bg_w, "y": (cy - side / 2) / bg_h,
            "w": side / bg_w, "h": side / bg_h}


def _rgb(value: str | None, default: str) -> str:
    v = (value or default).strip()
    return v if v else default


def _hex_triplet(value: str | None, default: str) -> str:
    """'#0F1A2E' -> '15,26,46' for rgba(); anything else falls back to default."""
    v = (value or default).lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    try:
        return ",".join(str(int(v[i:i + 2], 16)) for i in (0, 2, 4))
    except ValueError:
        return _hex_triplet(default, "#000000")


def _data_url(raw: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _intersects(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def find_chromium() -> str | None:
    """A Chromium binary for the CLI fallback (never the user's Google Chrome)."""
    for env in ("OPENMONTAGE_CHROMIUM", "CHROMIUM_PATH"):
        p = os.environ.get(env)
        if p and Path(p).is_file():
            return p
    cache = Path.home() / "Library" / "Caches" / "ms-playwright"
    if not cache.is_dir():
        cache = Path.home() / ".cache" / "ms-playwright"
    if cache.is_dir():
        patterns = ("chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
                    "chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
                    "chromium-*/chrome-linux*/chrome")
        for pat in patterns:
            hits = sorted(cache.glob(pat))
            if hits:
                return str(hits[-1])
    for name in ("chromium", "chromium-browser"):
        p = shutil.which(name)
        if p:
            return p
    return None


def _playwright_ok() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


class ThumbnailCompose(BaseTool):
    name = "thumbnail_compose"
    version = "0.2.0"
    tier = ToolTier.PUBLISH
    capability = "graphics"
    provider = "local"
    stability = ToolStability.BETA
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.DETERMINISTIC
    runtime = ToolRuntime.LOCAL

    dependencies = []
    install_instructions = (
        "Needs Pillow and headless Chromium: `pip install playwright && playwright install chromium` "
        "(or set OPENMONTAGE_CHROMIUM to a Chromium binary). Be Vietnam Pro ExtraBold is bundled "
        "as the offline fallback font."
    )
    agent_skills = []

    capabilities = ["compose_thumbnail"]
    supports = {"local_offline": True, "free": True, "vietnamese": True, "brand_logo": True,
                "aspects": list(SIZES)}
    best_for = [
        "YouTube / Shorts thumbnails: real frame or AI background + legible code-drawn headline",
        "placing the brand logo, and covering the Gemini web ✦ mark with it",
    ]
    not_good_for = ["generating the background image itself"]

    input_schema = {
        "type": "object",
        "required": ["background", "headline", "output_path"],
        "properties": {
            "background": {"type": "string", "description": "Background image (real frame or AI image, no text)."},
            "aspect": {"type": "string", "enum": list(SIZES), "default": "16:9",
                       "description": "16:9 -> 1280x720, 9:16 -> 1080x1920."},
            "headline": {
                "type": "array", "minItems": 1, "maxItems": 3,
                "description": "1-3 lines; accent=true paints the line in the accent colour; "
                               "scale (0.5-2.5, default 1) enlarges one line, e.g. a big number.",
                "items": {"type": "object", "required": ["text"], "properties": {
                    "text": {"type": "string"},
                    "accent": {"type": "boolean", "default": False},
                    "scale": {"type": "number", "minimum": 0.5, "maximum": 2.5},
                    "uppercase": {"type": "boolean", "description": "Per-line override, e.g. false "
                                                                   "for units like '150ms'."},
                }},
            },
            "kicker": {"type": "string", "description": "Small label above the headline."},
            "layout": {"type": "string", "enum": list(LAYOUTS), "default": "left"},
            "palette": {"type": "object", "properties": {
                "text": {"type": "string"}, "accent": {"type": "string"},
                "glow": {"type": "string", "description": "Glow colour on accent lines."},
                "scrim": {"type": "string", "description": "Gradient colour behind the text (default black)."},
            }},
            "logo": {"type": "object", "required": ["path"], "properties": {
                "path": {"type": "string"},
                "position": {"type": "string", "enum": list(LOGO_POSITIONS), "default": "top-left"},
            }},
            "cover_watermark": {"type": "object", "properties": {
                "enabled": {"type": "boolean"},
                "box": {"type": "object", "description": "Relative x, y, w, h on the ORIGINAL background. "
                                                         "Default: the Gemini web ✦ area.",
                        "properties": {k: {"type": "number"} for k in ("x", "y", "w", "h")}},
            }},
            "background_crop": {"type": "object", "description": "Relative x, y, w, h to keep before fitting "
                                                                 "(cut letterbox bars / source-channel logos).",
                                "properties": {k: {"type": "number"} for k in ("x", "y", "w", "h")}},
            "focus": {"type": "object", "description": "Relative point kept in frame when cover-cropping "
                                                       "(default centre).",
                      "properties": {"x": {"type": "number"}, "y": {"type": "number"}}},
            "uppercase": {"type": "boolean", "default": True},
            "scrim": {"type": "boolean", "default": True},
            "font_source": {"type": "string", "enum": ["auto", "local"], "default": "auto",
                            "description": "auto = Google Fonts Be Vietnam Pro 900, bundled ExtraBold if offline; "
                                           "local = bundled font only (no network)."},
            "output_path": {"type": "string"},
        },
    }
    output_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"}, "small_path": {"type": "string"},
            "width": {"type": "integer"}, "height": {"type": "integer"}, "bytes": {"type": "integer"},
            "warnings": {"type": "array", "items": {"type": "string"}},
        },
    }
    resource_profile = ResourceProfile(cpu_cores=1, ram_mb=512, vram_mb=0, disk_mb=0, network_required=False)
    side_effects = ["writes the thumbnail and <out>_small.png next to output_path"]
    user_visible_verification = ["Read <out>_small.png: headline legible, spelled right, no burned-in captions or source logos"]

    def get_status(self) -> ToolStatus:
        try:
            import PIL  # noqa: F401
        except ImportError:
            return ToolStatus.UNAVAILABLE
        if _playwright_ok() or find_chromium():
            return ToolStatus.AVAILABLE
        return ToolStatus.UNAVAILABLE

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        return 0.0

    # ------------------------------------------------------------------ inputs

    @staticmethod
    def _rel_box(value: Any) -> tuple[float, float, float, float] | None:
        if not isinstance(value, dict):
            return None
        try:
            x, y, w, h = (float(value[k]) for k in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            return None
        if w <= 0 or h <= 0:
            return None
        return x, y, w, h

    @staticmethod
    def _lines(headline: Any) -> list[dict[str, Any]] | str:
        if isinstance(headline, str):
            headline = [{"text": headline}]
        if not isinstance(headline, list) or not 1 <= len(headline) <= 3:
            return "headline must be a list of 1-3 lines ({text, accent?})"
        lines = []
        for item in headline:
            if isinstance(item, str):
                item = {"text": item}
            text = str((item or {}).get("text") or "").strip()
            if not text:
                return "every headline line needs non-empty text"
            scale = float(item.get("scale") or 1.0)
            lines.append({"text": text, "accent": bool(item.get("accent")),
                          "scale": min(2.5, max(0.5, scale)), "uppercase": item.get("uppercase")})
        return lines

    # -------------------------------------------------------------- background

    @staticmethod
    def _fit_background(bg_path: Path, W: int, H: int, crop, focus):
        """Crop + cover-fit to W x H. Returns (jpeg bytes, transform, bg size, ratio)."""
        from PIL import Image

        img = Image.open(bg_path).convert("RGB")
        bw, bh = img.size
        cx, cy, cw, ch = 0, 0, bw, bh
        if crop:
            rx, ry, rw, rh = crop
            cx, cy = max(0, round(rx * bw)), max(0, round(ry * bh))
            cw, ch = min(bw - cx, round(rw * bw)), min(bh - cy, round(rh * bh))
            img = img.crop((cx, cy, cx + cw, cy + ch))
        scale = max(W / cw, H / ch)
        sw, sh = max(W, round(cw * scale)), max(H, round(ch * scale))
        fx = min(1.0, max(0.0, float((focus or {}).get("x", 0.5))))
        fy = min(1.0, max(0.0, float((focus or {}).get("y", 0.5))))
        # keep the focus point as close to the frame centre as the crop allows
        left = min(sw - W, max(0, round(fx * sw - W / 2)))
        top = min(sh - H, max(0, round(fy * sh - H / 2)))
        img = img.resize((sw, sh), Image.LANCZOS).crop((left, top, left + W, top + H))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=95)
        transform = {"crop": (cx, cy), "scale": scale, "offset": (left, top)}
        return buf.getvalue(), transform, (bw, bh), 1.0 / scale

    @staticmethod
    def _map_box(box_rel, bg_size, tf) -> tuple[float, float, float, float]:
        bw, bh = bg_size
        x, y, w, h = box_rel
        s = tf["scale"]
        ox = (x * bw - tf["crop"][0]) * s - tf["offset"][0]
        oy = (y * bh - tf["crop"][1]) * s - tf["offset"][1]
        return ox, oy, w * bw * s, h * bh * s

    # -------------------------------------------------------------------- html

    def _html(self, *, W, H, aspect, layout, bg_url, lines, kicker, palette, uppercase,
              scrim, box_px, logo, plate, font_source) -> str:
        text_c = _rgb(palette.get("text"), "#FFFFFF")
        accent_c = _rgb(palette.get("accent"), "#FFC21A")
        glow = palette.get("glow")
        sc = _hex_triplet(palette.get("scrim"), "#000000")
        lh = 1.3 if uppercase else 1.2

        if not scrim:
            scrim_css = "none"
        elif aspect == "16:9":
            scrim_css = {
                "left": f"linear-gradient(90deg,rgba({sc},.88) 0%,rgba({sc},.62) 36%,rgba({sc},0) 62%)",
                "right": f"linear-gradient(270deg,rgba({sc},.88) 0%,rgba({sc},.62) 36%,rgba({sc},0) 62%)",
                "bottom": f"linear-gradient(180deg,rgba({sc},0) 35%,rgba({sc},.75) 72%,rgba({sc},.88) 100%)",
                "center": f"radial-gradient(ellipse 62% 58% at 50% 50%,rgba({sc},.62) 0%,rgba({sc},.35) 60%,rgba({sc},0) 100%)",
            }[layout]
        else:
            scrim_css = {
                "bottom": f"linear-gradient(180deg,rgba({sc},0) 0%,rgba({sc},0) 45%,rgba({sc},.8) 70%,rgba({sc},.9) 100%)",
            }.get(layout, f"linear-gradient(180deg,rgba({sc},0) 12%,rgba({sc},.72) 38%,rgba({sc},.72) 62%,rgba({sc},0) 88%)")

        justify = "flex-end" if layout == "bottom" else "center"
        align = {"left": "flex-start", "right": "flex-end"}.get(layout, "center")
        if aspect == "16:9" and layout == "bottom":
            align = "flex-start"
        text_align = {"flex-start": "left", "flex-end": "right"}.get(align, "center")

        bx0, by0, bx1, by1 = box_px
        glow_css = (f"0 0 .22em {glow}, 0 0 .5em {glow}," if glow else "")
        font_link = (f'<link rel="stylesheet" href="{GOOGLE_FONTS_CSS}">' if font_source == "auto" else "")
        font_face = ""
        if BUNDLED_FONT.is_file():
            font_face = ("@font-face{font-family:'BVP Bundled';font-weight:100 900;src:url("
                         + _data_url(BUNDLED_FONT.read_bytes(), "font/ttf") + ") format('truetype');}")

        def _cls(ln: dict[str, Any]) -> str:
            cls = "line hl" if ln["accent"] else "line"
            if ln["uppercase"] is False:
                cls += " keep"
            elif ln["uppercase"] is True:
                cls += " up"
            return cls

        line_html = "".join(
            f'<div class="{_cls(ln)}" style="--s:{ln["scale"]}">{escape(ln["text"])}</div>'
            for ln in lines)
        kicker_html = f'<div class="kicker">{escape(kicker)}</div>' if kicker else ""

        logo_html = ""
        if logo:
            lx, ly, lw, lh_ = logo["rect"]
            logo_html = (f'<img class="logo" src="{logo["url"]}" style="left:{lx}px;top:{ly}px;'
                         f'width:{lw}px;height:{lh_}px">')
        plate_html = ""
        if plate:
            px_, py_, ps = plate["rect"]
            pad = round(ps * 0.12)
            plate_html = (f'<div class="plate" style="left:{px_}px;top:{py_}px;width:{ps}px;height:{ps}px;'
                          f'padding:{pad}px;background:{plate["color"]}"><img src="{plate["url"]}"></div>')

        return f"""<!DOCTYPE html><html lang="vi"><head><meta charset="UTF-8">{font_link}
<style>
{font_face}
html,body{{margin:0;padding:0;background:#000}}
#t{{width:{W}px;height:{H}px;position:relative;overflow:hidden;background:#000 url({bg_url}) 0 0/{W}px {H}px no-repeat;
 font-family:'Be Vietnam Pro','BVP Bundled','Arial Black',sans-serif}}
#t::before{{content:'';position:absolute;inset:0;z-index:1;background:{scrim_css}}}
#box{{position:absolute;z-index:2;left:{bx0}px;top:{by0}px;width:{bx1 - bx0}px;height:{by1 - by0}px;
 display:flex;flex-direction:column;justify-content:{justify};align-items:{align};text-align:{text_align}}}
#stack{{display:flex;flex-direction:column;align-items:{align};--fs:{START_FONT[aspect]}px}}
.line{{width:max-content;white-space:nowrap;font-size:calc(var(--fs) * var(--s));font-weight:900;line-height:{lh};
 color:{text_c};letter-spacing:-.02em;{"text-transform:uppercase;" if uppercase else ""}
 -webkit-text-stroke:calc(var(--fs) * var(--s) * .04) rgba(0,0,0,.85);paint-order:stroke fill;
 text-shadow:.06em .06em 0 rgba(0,0,0,.9),0 0 .25em rgba(0,0,0,.6)}}
.line.keep{{text-transform:none;line-height:1.2}}
.line.up{{text-transform:uppercase;line-height:1.3}}
.line.hl{{color:{accent_c};text-shadow:{glow_css}.06em .06em 0 rgba(0,0,0,.9),0 0 .25em rgba(0,0,0,.6)}}
.kicker{{width:max-content;white-space:nowrap;font-size:calc(var(--fs) * .34);font-weight:800;letter-spacing:.08em;
 text-transform:uppercase;color:{text_c};opacity:.92;line-height:1.3;margin-bottom:.15em;
 -webkit-text-stroke:calc(var(--fs) * .012) rgba(0,0,0,.8);paint-order:stroke fill;text-shadow:.05em .05em 0 rgba(0,0,0,.85)}}
.logo{{position:absolute;z-index:3;object-fit:contain;filter:drop-shadow(0 2px 6px rgba(0,0,0,.55))}}
.plate{{position:absolute;z-index:4;box-sizing:border-box;border-radius:22%;display:flex;align-items:center;justify-content:center}}
.plate img{{max-width:100%;max-height:100%;object-fit:contain}}
</style></head><body><div id="t"><div id="box"><div id="stack">{kicker_html}{line_html}</div></div>{logo_html}{plate_html}</div>
<script>
async function fit() {{
  try {{ await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 8000))]); }} catch (e) {{}}
  const box = document.getElementById('box'), stack = document.getElementById('stack');
  const bw = box.clientWidth, bh = box.clientHeight;
  let fs = {START_FONT[aspect]}, fits = false;
  for (; fs >= {MIN_FONT[aspect]}; fs -= 2) {{
    stack.style.setProperty('--fs', fs + 'px');
    const r = stack.getBoundingClientRect();
    if (r.width <= bw && r.height <= bh) {{ fits = true; break; }}
  }}
  if (!fits) {{ fs = {MIN_FONT[aspect]}; stack.style.setProperty('--fs', fs + 'px'); }}
  const rects = [...document.querySelectorAll('.line,.kicker')].map(e => {{
    const r = e.getBoundingClientRect();
    return {{cls: e.className, x0: r.left, y0: r.top, x1: r.right, y1: r.bottom,
             fs: parseFloat(getComputedStyle(e).fontSize)}};
  }});
  let google = false, bundled = false;
  document.fonts.forEach(f => {{
    const fam = f.family.replace(/["']/g, '');
    if (f.status === 'loaded' && fam === 'Be Vietnam Pro') google = true;
    if (f.status === 'loaded' && fam === 'BVP Bundled') bundled = true;
  }});
  window.__result = {{fs, fits, rects, font: google ? 'google' : (bundled ? 'bundled' : 'system')}};
  document.title = 'done';
}}
window.addEventListener('load', fit);
</script></body></html>"""

    # ------------------------------------------------------------------ render

    @staticmethod
    def _render_playwright(html: str, W: int, H: int, out_png: Path, offline: bool) -> dict:
        from playwright.sync_api import TimeoutError as PWTimeout
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
                if offline:
                    page.route("**/*", lambda route: route.abort()
                               if route.request.url.startswith(("http:", "https:")) else route.continue_())
                try:
                    page.set_content(html, wait_until="load", timeout=20000)
                except PWTimeout:
                    pass
                page.wait_for_function("window.__result !== undefined", timeout=20000)
                result = page.evaluate("window.__result")
                page.locator("#t").screenshot(path=str(out_png), type="png")
            finally:
                browser.close()
        return result

    @staticmethod
    def _render_cli(html: str, W: int, H: int, out_png: Path) -> dict:
        exe = find_chromium()
        if not exe:
            raise RuntimeError("no Chromium found (install playwright or set OPENMONTAGE_CHROMIUM)")
        with tempfile.TemporaryDirectory(prefix="thumb_") as tmp:
            page = Path(tmp) / "thumb.html"
            page.write_text(html, encoding="utf-8")
            cmd = [exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                   f"--user-data-dir={Path(tmp) / 'profile'}", f"--window-size={W},{H}",
                   "--virtual-time-budget=10000", f"--screenshot={out_png}", page.as_uri()]
            subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        return {"fs": None, "fits": None, "rects": [], "font": "unknown"}

    # ----------------------------------------------------------------- execute

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        from PIL import Image

        start = time.time()
        bg_path = Path(str(inputs.get("background") or "")).expanduser()
        if not bg_path.is_file():
            return ToolResult(success=False, error=f"background not found: {bg_path}")
        aspect = inputs.get("aspect") or "16:9"
        if aspect not in SIZES:
            return ToolResult(success=False, error=f"aspect must be one of {list(SIZES)}")
        layout = inputs.get("layout") or "left"
        if layout not in LAYOUTS:
            return ToolResult(success=False, error=f"layout must be one of {list(LAYOUTS)}")
        lines = self._lines(inputs.get("headline"))
        if isinstance(lines, str):
            return ToolResult(success=False, error=lines)
        if not inputs.get("output_path"):
            return ToolResult(success=False, error="output_path is required")
        W, H = SIZES[aspect]
        short = min(W, H)
        palette = inputs.get("palette") or {}
        uppercase = inputs.get("uppercase", True) is not False
        font_source = inputs.get("font_source") or "auto"
        warnings: list[str] = []

        # logo
        logo_in = inputs.get("logo") or None
        logo_raw = None
        position = None
        if logo_in:
            lp = Path(str(logo_in.get("path") or "")).expanduser()
            if not lp.is_file():
                return ToolResult(success=False, error=f"logo not found: {lp}")
            position = logo_in.get("position") or "top-left"
            if position not in LOGO_POSITIONS:
                return ToolResult(success=False, error=f"logo.position must be one of {list(LOGO_POSITIONS)}")
            with Image.open(lp) as li:
                li = li.convert("RGBA")
                lsize = li.size
                buf = io.BytesIO()
                li.save(buf, "PNG")
                logo_raw = buf.getvalue()

        cover = inputs.get("cover_watermark") or {}
        cover_on = bool(cover.get("enabled"))
        if cover_on and not logo_raw:
            return ToolResult(success=False, error=(
                "cover_watermark needs a logo. Without a brand logo do not use this image: "
                "never crop or erase the AI watermark."))

        try:
            bg_jpeg, tf, bg_size, ratio = self._fit_background(
                bg_path, W, H, self._rel_box(inputs.get("background_crop")), inputs.get("focus"))
        except Exception as exc:  # noqa: BLE001 - unreadable image
            return ToolResult(success=False, error=f"cannot read background: {exc}")
        if ratio < MIN_BG_RATIO:
            warnings.append(f"background_upscaled: source region is {ratio:.2f}x the output "
                            f"(< {MIN_BG_RATIO}); expect softness, use a larger frame or `upscale`")

        n_words = sum(len(ln["text"].split()) for ln in lines)
        if n_words > MAX_HEADLINE_WORDS:
            warnings.append(f"headline_too_long: {n_words} words (max {MAX_HEADLINE_WORDS})")

        # text box, pushed away from the corner logo when they would overlap
        fx0, fy0, fx1, fy1 = TEXT_BOXES[aspect][layout]
        box = [fx0 * W, fy0 * H, fx1 * W, fy1 * H]
        logo_spec = plate_spec = None
        cover_info = None
        margin = round(0.03 * short)
        if cover_on:
            box_rel = self._rel_box(cover.get("box")) or tuple(default_watermark_box(*bg_size).values())
            ox, oy, ow, oh = self._map_box(box_rel, bg_size, tf)
            if ox + ow <= 0 or oy + oh <= 0 or ox >= W or oy >= H:
                cover_info = {"applied": False, "reason": "watermark area is outside the cropped frame"}
            else:
                side = max(ow, oh)
                px_, py_ = ox + ow / 2 - side / 2, oy + oh / 2 - side / 2
                plate_spec = {"rect": (round(px_), round(py_), round(side)),
                              "url": _data_url(logo_raw, "image/png"),
                              "color": cover.get("plate") or "#0B0B0C"}
                cover_info = {"applied": True, "box_px": [round(v) for v in (ox, oy, ow, oh)],
                              "box_rel": [round(v, 4) for v in box_rel]}
        if logo_raw and not (cover_on and position == "bottom-right" and plate_spec):
            lw = round(0.09 * short)
            lh = min(round(lw * lsize[1] / lsize[0]), 2 * lw)
            lx = margin if position.endswith("left") else W - margin - lw
            ly = margin if position.startswith("top") else H - margin - lh
            logo_spec = {"rect": (lx, ly, lw, lh), "url": _data_url(logo_raw, "image/png")}
            lrect = (lx, ly, lx + lw, ly + lh)
            if _intersects(lrect, tuple(box)):
                gap = round(0.02 * short)
                if position.startswith("top"):
                    box[1] = max(box[1], ly + lh + gap)
                else:
                    box[3] = min(box[3], ly - gap)
            if aspect == "16:9" and position == "bottom-right":
                warnings.append("logo_under_duration_badge: YouTube covers the bottom-right corner")
            if aspect == "16:9" and position == "top-right":
                warnings.append("logo_under_hover_icons: YouTube shows hover icons top-right")

        html = self._html(W=W, H=H, aspect=aspect, layout=layout,
                          bg_url=_data_url(bg_jpeg, "image/jpeg"), lines=lines,
                          kicker=(inputs.get("kicker") or "").strip(), palette=palette,
                          uppercase=uppercase, scrim=inputs.get("scrim", True) is not False,
                          box_px=[round(v) for v in box], logo=logo_spec, plate=plate_spec,
                          font_source=font_source)

        out = Path(inputs["output_path"]).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        png_out = out.with_suffix(".png")
        renderer = "playwright"
        try:
            if _playwright_ok():
                try:
                    measured = self._render_playwright(html, W, H, png_out, font_source == "local")
                except Exception as exc:  # noqa: BLE001 - browser missing etc.
                    if not find_chromium():
                        raise
                    renderer = f"chromium-cli (playwright failed: {str(exc)[:120]})"
                    measured = self._render_cli(html, W, H, png_out)
            else:
                renderer = "chromium-cli"
                measured = self._render_cli(html, W, H, png_out)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(success=False, error=f"render failed: {exc}")

        # checks on the rendered text
        rects = measured.get("rects") or []
        if not rects:
            warnings.append("safe_zone_unchecked: renderer returned no text measurements")
        if measured.get("fits") is False:
            warnings.append("headline_overflow: text does not fit its box even at the minimum size")
        line_fs = [r["fs"] for r in rects if "line" in r["cls"]]
        if line_fs and min(line_fs) < SMALL_TEXT_PX[aspect]:
            warnings.append(f"text_too_small: {min(line_fs):.0f}px (< {SMALL_TEXT_PX[aspect]}px); shorten the headline")
        hits: set[str] = set()
        for r in rects:
            rr = (r["x0"] / W, r["y0"] / H, r["x1"] / W, r["y1"] / H)
            if aspect == "16:9":
                hits |= {z for z, zr in OVERLAY_ZONES_16x9.items() if _intersects(rr, zr)}
            elif rr[1] < VERTICAL_BAND_9x16[0] or rr[3] > VERTICAL_BAND_9x16[1]:
                hits.add("outside_15_85_band")
        for z in sorted(hits):
            warnings.append(f"text_in_safe_zone: {z}")
        if font_source == "auto" and measured.get("font") not in ("google", None, "unknown"):
            warnings.append(f"font_fallback: Google Fonts unreachable, used {measured.get('font')} font")

        final = png_out
        if png_out.stat().st_size > MAX_BYTES:
            final = png_out.with_suffix(".jpg")
            with Image.open(png_out) as im:
                im.convert("RGB").save(final, "JPEG", quality=90, optimize=True)
            png_out.unlink(missing_ok=True)
        small = final.with_name(f"{final.stem}_small.png")
        with Image.open(final) as im:
            im.convert("RGB").resize(SMALL_SIZES[aspect], Image.LANCZOS).save(small, "PNG")

        return ToolResult(
            success=True,
            data={
                "path": str(final), "small_path": str(small), "width": W, "height": H,
                "aspect": aspect, "bytes": final.stat().st_size, "warnings": warnings,
                "headline": [ln["text"] for ln in lines], "words": n_words,
                "font": measured.get("font"), "font_size": measured.get("fs"),
                "renderer": renderer, "background_ratio": round(ratio, 3),
                "logo": ({"position": position, "rect": list(logo_spec["rect"])} if logo_spec else None),
                "cover_watermark": cover_info,
                "text_rects": [{k: (round(v) if isinstance(v, float) else v) for k, v in r.items()} for r in rects],
            },
            artifacts=[str(final), str(small)],
            duration_seconds=round(time.time() - start, 2),
        )


def _cli() -> None:  # pragma: no cover - manual use
    import sys

    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    r = ThumbnailCompose().execute(spec)
    print(json.dumps({"success": r.success, "error": r.error, "data": r.data}, ensure_ascii=False, indent=2))


if __name__ == "__main__":  # pragma: no cover
    _cli()
