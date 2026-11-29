"""Content-aware reframing helpers (16:9 graphics -> 9:16).

Pure numpy logic (bbox detection + per-shot decision) plus ffmpeg filter
builders. Used by ``auto_reframe`` strategies ``content_aware`` / ``fit_blur``.

Why: face tracking is meaningless on motion graphics, slides, screen
recordings and wide shots.  A blind centre crop chops text and numbers.  Here
we measure where the content actually is, per shot, and either crop a window
centred on it (only when the whole content fits) or fall back to a full-width
fit over a blurred copy of the video.
"""

from __future__ import annotations

import re
import subprocess
from typing import Any

import numpy as np

# ---------------------------------------------------------------- thresholds
ANALYSIS_W = 480            # analysis frame width (gray)
DIFF_THRESHOLD = 30         # luma distance from background that counts as content
EDGE_THRESHOLD = 28         # gradient magnitude that counts as content (thin text)
MIN_COL_FRACTION = 0.012    # a column needs this fraction of rows "on" to count
MIN_CONTENT_COLS = 0.02     # < 2 % of width as content => treat frame as empty
BBOX_PERCENTILE = 5         # percentile used for left/right edge over samples
CONTENT_MARGIN = 0.02       # margin (fraction of source width) each side of bbox
SCENE_THRESHOLD = 0.30      # ffmpeg scene score
MIN_SHOT_SECONDS = 0.8      # shots shorter than this are merged into neighbours
MAX_ZOOM = 1.6             # fit_blur zoom cap
PAN_MIN_TRAVEL = 0.30       # pan only if centre moves > 30 % of window width


# ------------------------------------------------------------- bbox (numpy)
def content_bbox_x(gray: np.ndarray) -> tuple[float, float] | None:
    """Horizontal extent of content in a gray frame, as fractions (x0, x1).

    Content = pixels clearly different from the dominant background luma, plus
    strong gradients so thin text on a near-background colour still counts.
    Returns None for an empty frame.
    """
    g = gray.astype(np.int16)
    h, w = g.shape
    hist = np.bincount((g >> 3).ravel(), minlength=32)
    bg = int(np.argmax(hist)) * 8 + 4
    mask = np.abs(g - bg) > DIFF_THRESHOLD
    gx = np.abs(np.diff(g, axis=1, prepend=g[:, :1]))
    gy = np.abs(np.diff(g, axis=0, prepend=g[:1, :]))
    mask |= np.maximum(gx, gy) > EDGE_THRESHOLD
    cols = mask.sum(axis=0) >= max(2, int(round(MIN_COL_FRACTION * h)))
    idx = np.flatnonzero(cols)
    if idx.size == 0 or idx.size < MIN_CONTENT_COLS * w:
        return None
    return float(idx[0]) / w, float(idx[-1] + 1) / w


def shot_bbox(samples: list[tuple[float, float] | None]) -> tuple[float, float] | None:
    """Percentile bbox over per-frame extents (covers motion inside a shot)."""
    valid = [s for s in samples if s is not None]
    if not valid:
        return None
    xs0 = np.array([s[0] for s in valid])
    xs1 = np.array([s[1] for s in valid])
    return float(np.percentile(xs0, BBOX_PERCENTILE)), float(np.percentile(xs1, 100 - BBOX_PERCENTILE))


def zoom_window(bbox: tuple[float, float] | None, src_w: int, margin: float,
                max_zoom: float = MAX_ZOOM) -> tuple[float, int]:
    """fit_blur zoom: window of src_w/zoom px centred on bbox; bbox+margin always inside.

    zoom = clamp(1 / (bbox_w + 2*margin), 1, max_zoom). Returns (zoom, window_x).
    """
    if bbox is None:
        return 1.0, 0
    bw = bbox[1] - bbox[0] + 2 * margin
    zoom = float(min(max(1.0 / max(bw, 1e-6), 1.0), max_zoom))
    ww = src_w / zoom
    x = (bbox[0] + bbox[1]) / 2 * src_w - ww / 2
    return round(zoom, 3), int(round(max(0.0, min(x, src_w - ww))))


def _fit_fields(bbox_full, src_w, margin, max_zoom) -> dict:
    z, wx = zoom_window(bbox_full, src_w, margin, max_zoom)
    return {"zoom": z, "window_x": wx}


def decide_shot(
    samples: list[tuple[float, float] | None],
    sample_times: list[float],
    src_w: int,
    crop_w: int,
    margin: float = CONTENT_MARGIN,
    max_zoom: float = MAX_ZOOM,
) -> dict[str, Any]:
    """Decide crop vs fit_blur for one shot.

    ``samples``: per-frame (x0, x1) fractions (None = empty), ``sample_times``
    relative to shot start.  Returns a dict with ``strategy`` (``crop`` or
    ``fit_blur``), ``reason``, ``bbox`` and, for crop, ``crop_x`` (static) or
    ``keyframes`` [(t, x)] for a pan.
    """
    bb = shot_bbox(samples)
    if bb is None:
        return {"strategy": "fit_blur", "reason": "no content detected", "bbox": None, "bbox_full": None,
                "zoom": 1.0, "window_x": 0}
    x0, x1 = bb[0] * src_w, bb[1] * src_w
    m = margin * src_w
    need = (x1 - x0) + 2 * m
    valid = [v for v in samples if v is not None]
    full = (min(v[0] for v in valid), max(v[1] for v in valid))
    info = {"bbox": [round(bb[0], 3), round(bb[1], 3)], "bbox_full": [round(full[0], 4), round(full[1], 4)], "need_px": round(need), "window_px": crop_w}

    def clamp(x: float) -> int:
        return int(max(0, min(round(x), src_w - crop_w)))

    if need <= crop_w:
        cxs = [((s[0] + s[1]) / 2) * src_w for s in samples if s is not None]
        # centre on the shot bbox; pan only for large, real travel
        travel = (max(cxs) - min(cxs)) if cxs else 0.0
        if travel <= PAN_MIN_TRAVEL * crop_w or len(cxs) < 3:
            return {"strategy": "crop", "reason": "content fits window", "crop_x": clamp((x0 + x1) / 2 - crop_w / 2), **info}

    # Union does not fit. Could each frame fit on its own (content moves)?
    pts = [(t, s) for t, s in zip(sample_times, samples) if s is not None]
    widths = [(s[1] - s[0]) * src_w + 2 * m for _, s in pts]
    if len(pts) >= 3 and widths and max(widths) <= crop_w:
        cx = np.array([((s[0] + s[1]) / 2) * src_w for _, s in pts])
        ts = np.array([t for t, _ in pts])
        k = 3
        cs = np.convolve(np.pad(cx, (k // 2, k // 2), mode="edge"), np.ones(k) / k, mode="valid")
        if cs.max() - cs.min() > PAN_MIN_TRAVEL * crop_w:
            kfs = [(round(float(t), 3), clamp(c - crop_w / 2)) for t, c in zip(ts, cs)]
            return {"strategy": "crop", "reason": "content moves, smooth pan", "keyframes": kfs, **info}
    if need <= crop_w:
        return {"strategy": "crop", "reason": "content fits window", "crop_x": clamp((x0 + x1) / 2 - crop_w / 2), **info}
    return {"strategy": "fit_blur", "reason": "content wider than 9:16 window", **info,
            **_fit_fields(full, src_w, margin, max_zoom)}


# -------------------------------------------------------------- ffmpeg io
def detect_shots(path: str, duration: float, threshold: float = SCENE_THRESHOLD,
                 min_shot: float = MIN_SHOT_SECONDS) -> list[tuple[float, float | None]]:
    """Shot list [(start, end)] via ffmpeg scene detection (last end = None)."""
    cmd = ["ffmpeg", "-nostdin", "-i", path, "-an",
           "-vf", f"scale=320:-2,select='gt(scene,{threshold})',showinfo",
           "-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, text=True)
    cuts = sorted({float(m.group(1)) for m in re.finditer(r"pts_time:([0-9.]+)", p.stderr)})
    bounds = [0.0]
    for c in cuts:
        if c - bounds[-1] >= min_shot and duration - c >= min_shot:
            bounds.append(c)
    return [(bounds[i], bounds[i + 1] if i + 1 < len(bounds) else None) for i in range(len(bounds))]


def sample_gray_frames(path: str, duration: float, fps: float = 4.0,
                       max_frames: int = 1500, pre_crop: dict | None = None) -> tuple[np.ndarray, float]:
    """Decode the video once to small gray frames. Returns (frames[N,H,W], fps).

    ``pre_crop`` (``{x, y, w, h}`` source px, e.g. a letterbox crop) is applied first.
    """
    fps = min(fps, max_frames / max(duration, 1.0))
    fps = max(fps, 0.05)
    if pre_crop:
        sw, sh = int(pre_crop["w"]), int(pre_crop["h"])
    else:
        pr = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "csv=p=0", path], capture_output=True, text=True)
        sw, sh = (int(v) for v in pr.stdout.strip().split(",")[:2])
    aw = ANALYSIS_W
    ah = max(2, int(round(aw * sh / sw / 2)) * 2)
    pre = crop_filter(pre_crop) + "," if pre_crop else ""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-an",
           "-vf", f"{pre}fps={fps},scale={aw}:{ah}:flags=area,format=gray",
           "-f", "rawvideo", "-"]
    p = subprocess.run(cmd, capture_output=True)
    buf = np.frombuffer(p.stdout, dtype=np.uint8)
    n = buf.size // (aw * ah)
    return buf[: n * aw * ah].reshape(n, ah, aw), fps


# ---------------------------------------------------------------- letterbox
LETTERBOX_LIMIT = 24          # cropdetect black limit (8-bit luma; a row is "black" if its mean <= this)
LETTERBOX_MIN_FRACTION = 0.04  # a side is cut only if its bar is >= 4 % of that dimension
LETTERBOX_SAMPLES = 7         # segments probed across the clip
LETTERBOX_SEGMENT = 1.0       # seconds per probed segment
LETTERBOX_MIN_KEEP = 0.5      # never keep less than 50 % of a dimension (dark footage, not bars)
_CROPDETECT_RE = re.compile(r"crop=(-?\d+):(-?\d+):(-?\d+):(-?\d+)")


def parse_cropdetect(stderr: str, instance: str | None = None) -> tuple[int, int, int, int] | None:
    """Last valid ``crop=w:h:x:y`` of a cropdetect log (all-black frames give w/h <= 0).

    ``instance`` keeps only lines of the filter instance ``cropdetect@<instance>``.
    """
    if instance is not None:
        tag = f"[cropdetect@{instance} "
        stderr = "\n".join(ln for ln in stderr.splitlines() if tag in ln)
    last = None
    for m in _CROPDETECT_RE.finditer(stderr):
        w, h, x, y = (int(v) for v in m.groups())
        if w > 0 and h > 0 and x >= 0 and y >= 0:
            last = (w, h, x, y)
    return last


def _floor_even(v: float) -> int:
    return max(0, int(v) // 2 * 2)


def letterbox_box(samples: list[tuple[int, int, int, int] | None], src_w: int, src_h: int,
                  min_fraction: float = LETTERBOX_MIN_FRACTION) -> dict[str, int] | None:
    """Kept region from per-segment cropdetect results ``(w, h, x, y)``.

    Each bar (top/bottom/left/right) is the median over segments, floored to an
    even number of pixels (never cuts picture), and dropped when it is smaller
    than ``min_fraction`` of that dimension.  Returns ``{x, y, w, h, top,
    bottom, left, right}`` in source pixels, or None when nothing is cut.
    """
    valid = [s for s in samples if s is not None and s[0] > 0 and s[1] > 0]
    if not valid or src_w <= 0 or src_h <= 0:
        return None
    med = lambda vals: float(np.median(np.array(vals, dtype=float)))  # noqa: E731
    bars = {
        "top": med([s[3] for s in valid]),
        "bottom": med([src_h - (s[3] + s[1]) for s in valid]),
        "left": med([s[2] for s in valid]),
        "right": med([src_w - (s[2] + s[0]) for s in valid]),
    }
    out: dict[str, int] = {}
    for side, v in bars.items():
        dim = src_h if side in ("top", "bottom") else src_w
        v = _floor_even(v)
        out[side] = v if v >= min_fraction * dim else 0
    w = src_w - out["left"] - out["right"]
    h = src_h - out["top"] - out["bottom"]
    w -= w % 2
    h -= h % 2
    if not any(out.values()) or w < LETTERBOX_MIN_KEEP * src_w or h < LETTERBOX_MIN_KEEP * src_h:
        return None
    return {"x": out["left"], "y": out["top"], "w": w, "h": h, **out}


def cropdetect_samples(path: str, duration: float, samples: int = LETTERBOX_SAMPLES,
                       segment: float = LETTERBOX_SEGMENT,
                       limit: int = LETTERBOX_LIMIT) -> list[tuple[int, int, int, int] | None]:
    """Run ``ffmpeg cropdetect`` on ``samples`` short segments spread over the clip.

    ``reset=0`` makes each segment report the union of its frames, so a dark
    frame inside the segment cannot shrink the box.

    Top/bottom bars are measured on the central half of the width and left/right
    bars on the central half of the height: cropdetect treats a row as picture
    when its mean luma exceeds ``limit``, so a bright channel logo in a corner of
    a bar would otherwise make the whole bar look like picture.
    """
    duration = max(float(duration or 0.0), 0.0)
    n = max(1, samples if duration > segment * 2 else 1)
    seg = min(segment, duration) if duration > 0 else segment
    out: list[tuple[int, int, int, int] | None] = []
    for k in range(n):
        t = max(0.0, (k + 0.5) / n * duration - seg / 2) if duration > 0 else 0.0
        cd = f"limit={limit}:round=2:reset=0"
        graph = (f"[0:v]split=2[a][b];"
                 f"[a]crop=iw/2:ih:iw/4:0,cropdetect@v={cd}[va];"
                 f"[b]crop=iw:ih/2:0:ih/4,cropdetect@h={cd}[vb]")
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-ss", f"{t:.3f}", "-t", f"{seg:.3f}", "-i", path,
               "-an", "-filter_complex", graph,
               "-map", "[va]", "-f", "null", "-", "-map", "[vb]", "-f", "null", "-"]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            out.append(None)
            continue
        v = parse_cropdetect(p.stderr, "v")  # y, h valid (full height)
        h = parse_cropdetect(p.stderr, "h")  # x, w valid (full width)
        out.append((h[0], v[1], h[2], v[3]) if v and h else None)
    return out


def detect_letterbox(path: str, duration: float, src_w: int, src_h: int,
                     min_fraction: float = LETTERBOX_MIN_FRACTION,
                     samples: int = LETTERBOX_SAMPLES) -> dict[str, Any]:
    """Detect letterbox/pillarbox bars. Always returns a report dict.

    ``applied`` is True when a crop should be done before reframing; then
    ``crop_px`` = ``{x, y, w, h}`` (source pixels) and ``crop_rel`` = the same as
    fractions of the source (usable as ``thumbnail_compose.background_crop``).
    """
    raw = cropdetect_samples(path, duration, samples)
    box = letterbox_box(raw, src_w, src_h, min_fraction)
    report: dict[str, Any] = {
        "applied": box is not None, "source": f"{src_w}x{src_h}", "min_fraction": min_fraction,
        "samples": [list(s) if s else None for s in raw],
    }
    if box:
        report["bars_px"] = {k: box[k] for k in ("top", "bottom", "left", "right")}
        report["crop_px"] = {k: box[k] for k in ("x", "y", "w", "h")}
        report["crop_rel"] = {
            "x": round(box["x"] / src_w, 4), "y": round(box["y"] / src_h, 4),
            "w": round(box["w"] / src_w, 4), "h": round(box["h"] / src_h, 4),
        }
        report["ffmpeg_crop"] = f"crop={box['w']}:{box['h']}:{box['x']}:{box['y']}"
    return report


def crop_filter(box: dict | None) -> str:
    """``crop=w:h:x:y`` for a ``crop_px`` box, or ``""``."""
    if not box:
        return ""
    return f"crop={box['w']}:{box['h']}:{box['x']}:{box['y']}"


MIN_RUN_SECONDS = 2.0       # crop/fit runs shorter than this are absorbed (no flicker)


def _split_runs(extents: list, times: list[float], src_w: int, crop_w: int,
                margin: float, fps: float) -> list[tuple[int, int]]:
    """Split one shot into runs of consistently narrow/wide content.

    Returns index ranges [(i0, i1)) into ``extents``.  Short runs merge into the
    previous one, and a merged run is always treated as wide (safe).
    """
    def narrow(e):
        return e is not None and (e[1] - e[0]) * src_w + 2 * margin * src_w <= crop_w
    flags = [narrow(e) for e in extents]
    runs: list[list] = []
    for i, f in enumerate(flags):
        if runs and runs[-1][2] == f:
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1, f])
    min_n = max(2, int(MIN_RUN_SECONDS * fps))
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for k, r in enumerate(runs):
            if r[1] - r[0] < min_n:
                # absorb into a wide neighbour if any, else the longer one
                nb = [j for j in (k - 1, k + 1) if 0 <= j < len(runs)]
                nb.sort(key=lambda j: (runs[j][2], -(runs[j][1] - runs[j][0])))
                j = nb[0]
                runs[j][0], runs[j][1] = min(runs[j][0], r[0]), max(runs[j][1], r[1])
                runs[j][2] = runs[j][2] and r[2] if r[1] - r[0] >= 1 and runs[j][2] != r[2] else runs[j][2]
                del runs[k]
                changed = True
                break
    return [(r[0], r[1]) for r in runs]


def analyse_shots(frames: np.ndarray, fps: float, shots: list[tuple[float, float | None]],
                  duration: float, src_w: int, crop_w: int, margin: float = CONTENT_MARGIN,
                  max_zoom: float = MAX_ZOOM) -> list[dict]:
    extents = [content_bbox_x(f) for f in frames]
    out = []
    for start, end in shots:
        shot_first = len(out)
        e = duration if end is None else end
        i0 = int(np.ceil(start * fps - 1e-6))
        i1 = max(i0 + 1, int(np.ceil(e * fps - 1e-6)))
        idx = list(range(min(i0, len(frames) - 1), min(i1, len(frames))))
        if not idx:
            idx = [len(frames) - 1]
        # skip first 0.25 s of a shot: transitions often fade in
        later = [i for i in idx if i / fps - start >= 0.25]
        if len(later) >= 2:
            idx = later
        runs = _split_runs([extents[i] for i in idx], [i / fps for i in idx], src_w, crop_w, margin, fps)
        for r0, r1 in runs:
            ri = idx[r0:r1]
            rs = start if r0 == 0 else ri[0] / fps
            re_ = e if r1 == len(idx) else idx[r1] / fps
            d = decide_shot([extents[i] for i in ri], [i / fps - rs for i in ri], src_w, crop_w, margin, max_zoom)
            d.update({"start": round(rs, 3), "end": round(re_, 3), "samples": len(ri)})
            if len(out) > shot_first and d["strategy"] == "fit_blur" and out[-1]["strategy"] == "fit_blur":
                # adjacent fit_blur runs inside ONE scene shot: merge, zoom on the union bbox
                prev = out[-1]
                prev["end"] = d["end"]
                prev["samples"] += d["samples"]
                if d.get("bbox") and prev.get("bbox"):
                    prev["bbox"] = [min(prev["bbox"][0], d["bbox"][0]), max(prev["bbox"][1], d["bbox"][1])]
                    prev["bbox_full"] = [min(prev["bbox_full"][0], d["bbox_full"][0]),
                                         max(prev["bbox_full"][1], d["bbox_full"][1])]
                    prev.update(_fit_fields(prev["bbox_full"], src_w, margin, max_zoom))
                continue
            out.append(d)
    return out


# ---------------------------------------------------------- filter building
def fit_blur_chain(i: int, out_w: int, out_h: int, fit_scale: float, fit_y: float,
                   src_w: int = 0, zoom: float = 1.0, window_x: int = 0) -> str:
    """Filter chain (input [s{i}], output [o{i}]) for a fit_blur shot.

    With ``zoom`` > 1 the foreground is the source window [window_x, window_x+src_w/zoom)
    (full height) scaled to the output width; empty margins are trimmed, nothing else.
    """
    pre = ""
    if zoom > 1.0 and src_w:
        ww = int(round(src_w / zoom / 2)) * 2
        pre = f"crop={ww}:ih:{min(window_x, src_w - ww)}:0,"
        fit_scale = 1.0
    fw = int(round(out_w * fit_scale / 2)) * 2
    fg = f"{pre}scale={fw}:-2:flags=lanczos"
    if fw > out_w:
        fg += f",crop={out_w}:ih:(iw-{out_w})/2:0"
    sw, sh = max(2, out_w // 8 // 2 * 2), max(2, out_h // 8 // 2 * 2)
    return (
        f"[s{i}]split=2[a{i}][b{i}];"
        f"[a{i}]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},"
        f"scale={sw}:{sh}:flags=area,gblur=sigma=10,scale={out_w}:{out_h}:flags=bicubic,"
        f"eq=brightness=-0.35:saturation=0.7[bg{i}];"
        f"[b{i}]{fg}[fg{i}];"
        f"[bg{i}][fg{i}]overlay=x=(W-w)/2:y=(H-h)*{fit_y:.4f}:format=auto,setsar=1[o{i}]"
    )


def crop_chain(i: int, decision: dict, crop_w: int, crop_h: int, out_w: int, out_h: int) -> str:
    if "keyframes" in decision:
        kfs = decision["keyframes"]
        expr = str(kfs[0][1])
        for (t0, x0), (t1, x1) in zip(kfs, kfs[1:]):
            if x1 != x0 and t1 > t0:
                expr += f"+({x1 - x0})*clip((t-{t0})/{t1 - t0:.3f},0,1)"
        x = f"'{expr}'"
    else:
        x = str(decision["crop_x"])
    return f"[s{i}]crop={crop_w}:{crop_h}:{x}:0,scale={out_w}:{out_h}:flags=lanczos,setsar=1[o{i}]"


def build_filter_graph(decisions: list[dict], crop_w: int, crop_h: int, out_w: int, out_h: int,
                       fit_scale: float, fit_y: float, src_w: int = 0, pre_crop: dict | None = None) -> str:
    """``pre_crop`` (letterbox crop, source px) is applied to the input before any shot chain;
    then ``src_w``/``crop_w``/``crop_h`` are in the cropped frame's pixels."""
    n = len(decisions)
    parts = []
    pre = crop_filter(pre_crop) or "null"
    if n == 1:
        parts.append(f"[0:v]{pre}[in0]")
    else:
        lead = "" if pre == "null" else pre + ","
        parts.append("[0:v]%ssplit=%d%s" % (lead, n, "".join(f"[in{i}]" for i in range(n))))
    for i, d in enumerate(decisions):
        tr = f"start={d['start']}" + ("" if i == n - 1 else f":end={d['end']}")
        parts.append(f"[in{i}]trim={tr},setpts=PTS-STARTPTS[s{i}]")
        if d["strategy"] == "crop":
            parts.append(crop_chain(i, d, crop_w, crop_h, out_w, out_h))
        else:
            parts.append(fit_blur_chain(i, out_w, out_h, fit_scale, fit_y, src_w,
                                                 d.get("zoom", 1.0), d.get("window_x", 0)))
    parts.append("".join(f"[o{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0,setsar=1,format=yuv420p[vout]")
    return ";".join(parts)


def whole_video_decisions(strategy: str, duration: float, src_w: int, crop_w: int) -> list[dict]:
    """Single-shot plan for strategy ``fit_blur`` / ``center``."""
    base = {"start": 0.0, "end": round(duration, 3), "samples": 0}
    if strategy == "fit_blur":
        return [{"strategy": "fit_blur", "reason": "forced fit_blur", **base}]
    return [{"strategy": "crop", "reason": "forced center", "crop_x": (src_w - crop_w) // 2 // 2 * 2, **base}]
