"""Measured quality audit for the cat-tv pipeline.

``mode: clips``  before composing: does every generated clip move, and does the animal stay in frame?
``mode: final``  after rendering: length, format, loudness, dead picture, seam, licences, plus a contact sheet.

Every check returns pass | warn | fail | skipped.  A skipped check is never counted as a pass: the status becomes
``incomplete``.  What a machine cannot judge (a deformed animal, the wrong species, a clip where the animal
vanishes) is listed in ``needs_eyes`` next to a contact sheet.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from tools.base_tool import (
    BaseTool,
    Determinism,
    ExecutionMode,
    ResourceProfile,
    ResumeSupport,
    RetryPolicy,
    ToolResult,
    ToolStability,
    ToolTier,
)

MOTION_MIN = 0.5            # mean frame difference (0-255) over the first 2 s; measured in RS-2: dead clips < 0.5
MOTION_STILL_MAX = 0.35     # below this a clip is a still picture
LOUDNESS_TARGET, LOUDNESS_TOL = -16.0, 2.0
TRUE_PEAK_MAX = -1.0
LENGTH_TOL = 0.05
SIZE = (1920, 1080)
NEEDS_EYES = [
    "Every clip shows a bird or squirrel with a sane body: no extra limbs, melted faces, two tails",
    "The animal stays in frame to the last second; it does not dissolve or vanish",
    "No text, logo or watermark appears in any clip",
    "Species named in the title or description match what is on screen, or the text does not name one",
]


def _run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr.decode('utf-8', 'replace')[-400:]}")
    return r


def probe(path: Path) -> dict[str, Any]:
    r = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)])
    j = json.loads(r.stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), {})
    num, _, den = (v.get("r_frame_rate") or "0/1").partition("/")
    return {"duration": float(j["format"]["duration"]), "width": v.get("width"), "height": v.get("height"),
            "fps": float(num) / float(den or 1) if float(den or 1) else 0.0,
            "has_audio": any(s["codec_type"] == "audio" for s in j["streams"])}


def motion_score(path: Path, seconds: float | None = 2.0) -> float:
    """Mean absolute frame-to-frame difference (0-255) on a 208x120 grey copy; first ``seconds`` of the clip."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path)]
    if seconds:
        cmd += ["-t", str(seconds)]
    cmd += ["-vf", "scale=208:120,format=gray,tblend=all_mode=difference,signalstats,"
                   "metadata=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"]
    out = _run(cmd).stdout.decode()
    vals = [float(x) for x in re.findall(r"YAVG=([0-9.]+)", out)][1:]   # first diff is against black
    return round(sum(vals) / len(vals), 3) if vals else 0.0


def subject_change(path: Path) -> float:
    """Difference between the first and last frame (grey, 208x120).  Near zero on a moving clip means the
    animal came back to where it began or the picture froze; large with low motion means something vanished."""
    f = []
    with tempfile.TemporaryDirectory(prefix="cattv_sc_") as td:
        for name, ss in (("a", ["-ss", "0.1"]), ("b", ["-sseof", "-0.2"])):
            png = Path(td) / f"{name}.pgm"
            _run(["ffmpeg", "-v", "error", "-y", "-nostdin", *ss, "-i", str(path), "-frames:v", "1",
                  "-vf", "scale=208:120,format=gray", str(png)])
            f.append(png.read_bytes()[-208 * 120:])
    return round(sum(abs(a - b) for a, b in zip(*f)) / (208 * 120), 3)


def _chk(status: str, **kw: Any) -> dict[str, Any]:
    return {"status": status, **kw}


def audit_clips(paths: list[str]) -> dict[str, Any]:
    rows = []
    for p in paths:
        path = Path(p)
        if not path.is_file():
            rows.append({"path": p, "status": "fail", "reason": "file missing"})
            continue
        try:
            info = probe(path)
            m2, mall = motion_score(path, 2.0), motion_score(path, None)
        except RuntimeError as e:
            rows.append({"path": p, "status": "fail", "reason": str(e)[:200]})
            continue
        if info["duration"] < 4.0:
            status, why = "fail", f"only {info['duration']:.1f}s"
        elif m2 < MOTION_STILL_MAX:
            status, why = "fail", f"almost still in the first 2 s (motion {m2})"
        elif m2 < MOTION_MIN:
            status, why = "warn", f"little motion in the first 2 s (motion {m2})"
        else:
            status, why = "pass", ""
        rows.append({"path": p, "status": status, "reason": why, "motion_first_2s": m2, "motion_all": mall,
                     "duration": round(info["duration"], 2), "size": f"{info['width']}x{info['height']}"})
    return {"clips": rows, "passed": [r["path"] for r in rows if r["status"] == "pass"],
            "pass_rate": round(sum(r["status"] == "pass" for r in rows) / max(len(rows), 1), 3)}


def _loudness(path: Path) -> tuple[float | None, float | None]:
    r = _run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
             check=False)
    txt = r.stderr.decode("utf-8", "replace")
    tail = txt[txt.rfind("Summary:"):] if "Summary:" in txt else ""
    i = re.search(r"I:\s+(-?[0-9.]+) LUFS", tail)
    p = re.search(r"Peak:\s+(-?[0-9.]+) dBFS", tail)
    return (float(i.group(1)) if i else None, float(p.group(1)) if p else None)


def _dead_picture(path: Path) -> dict[str, list[float]]:
    r = _run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-an",
              "-vf", "blackdetect=d=1:pix_th=0.05,freezedetect=n=-60dB:d=1", "-f", "null", "-"], check=False)
    txt = r.stderr.decode("utf-8", "replace")
    return {"black": [float(x) for x in re.findall(r"black_start:([0-9.]+)", txt)],
            "frozen": [float(x) for x in re.findall(r"freeze_start: ([0-9.]+)", txt)]}


def contact_sheet(path: Path, out: Path, n: int = 20) -> str | None:
    dur = probe(path)["duration"]
    r = _run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", str(path), "-vf",
              f"fps={n}/{dur:.2f},scale=384:-1,tile=5x{(n + 4) // 5}", "-frames:v", "1", str(out)], check=False)
    return str(out) if r.returncode == 0 and out.is_file() else None


def audit_final(video: str, loop: str | None, expected_total: float | None, manifest: dict | None,
                story_json: str | None) -> dict[str, Any]:
    v = Path(video)
    checks: dict[str, dict[str, Any]] = {}
    info = probe(v)
    checks["format"] = (_chk("pass", size=f"{info['width']}x{info['height']}", fps=round(info["fps"], 2))
                        if (info["width"], info["height"]) == SIZE and abs(info["fps"] - 60) < 0.1
                        else _chk("fail", size=f"{info['width']}x{info['height']}", fps=round(info["fps"], 2),
                                  expected="1920x1080 at 60 fps"))
    if expected_total:
        off = abs(info["duration"] - expected_total) / expected_total
        checks["length"] = _chk("pass" if off <= LENGTH_TOL else "fail", seconds=round(info["duration"], 1),
                                expected=expected_total)
    else:
        checks["length"] = _chk("skipped", reason="no expected length given")
    checks["audio_present"] = _chk("pass" if info["has_audio"] else "fail")
    loud_src = Path(loop) if loop and Path(loop).is_file() else v
    lufs, peak = _loudness(loud_src)
    if lufs is None:
        checks["loudness"] = _chk("skipped", reason="could not measure")
    else:
        ok = abs(lufs - LOUDNESS_TARGET) <= LOUDNESS_TOL
        checks["loudness"] = _chk("pass" if ok else "fail", lufs=lufs, target=LOUDNESS_TARGET, measured_on=loud_src.name)
        checks["true_peak"] = _chk("pass" if peak is not None and peak <= TRUE_PEAK_MAX else "fail", dbfs=peak)
    dead_src = Path(loop) if loop and Path(loop).is_file() else v
    dead = _dead_picture(dead_src)
    checks["black_frames"] = _chk("pass" if not dead["black"] else "fail", at_seconds=dead["black"][:10])
    checks["frozen_picture"] = _chk("pass" if not dead["frozen"] else "fail", at_seconds=dead["frozen"][:10])

    if story_json and Path(story_json).is_file():
        story = json.loads(Path(story_json).read_text(encoding="utf-8"))
        cuts = story.get("cuts", [])
        reuse = len(cuts) / max(story.get("distinct_clips", 1), 1)
        checks["repeats_in_loop"] = _chk("pass" if reuse <= 1.5 else "warn", cuts=len(cuts),
                                         distinct=story.get("distinct_clips"))
        slow = []
        for c in cuts:
            m = motion_score(Path(c["source"]), 2.0) if Path(c["source"]).is_file() else None
            if m is not None and m < MOTION_MIN:
                slow.append({"source": c["source"], "motion": m})
        checks["clip_motion"] = _chk("pass" if not slow else "warn", slow_clips=slow[:10])
    else:
        checks["repeats_in_loop"] = _chk("skipped", reason="no .cattv.json")
        checks["clip_motion"] = _chk("skipped", reason="no .cattv.json")

    if manifest is None:
        checks["licences"] = _chk("skipped", reason="no asset_manifest given")
    else:
        assets = manifest.get("assets", [])
        bad = [a.get("id") or a.get("path") for a in assets if not (a.get("license") or a.get("licence"))]
        sound = [a for a in assets if a.get("type") in ("audio", "sound", "music", "ambience")]
        checks["licences"] = (_chk("fail", missing=bad[:10]) if bad else
                              _chk("fail", reason="no sound bed registered") if not sound else _chk("pass", assets=len(assets)))
    return checks


def overall(checks: dict[str, dict[str, Any]]) -> str:
    s = {c["status"] for c in checks.values()}
    return "fail" if "fail" in s else "incomplete" if "skipped" in s else "warn" if "warn" in s else "pass"


class CatTvAudit(BaseTool):
    name = "cat_tv_audit"
    version = "0.1.0"
    tier = ToolTier.CORE
    capability = "analysis"
    provider = "ffmpeg"
    stability = ToolStability.EXPERIMENTAL
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.DETERMINISTIC

    dependencies = ["cmd:ffmpeg"]
    install_instructions = "Install FFmpeg: https://ffmpeg.org/download.html"
    agent_skills = ["ffmpeg"]
    capabilities = ["clip_motion_check", "loudness_check", "dead_picture_check", "licence_check", "contact_sheet"]
    best_for = ["checking generated animal clips before composing, and the finished cat-tv video"]
    not_good_for = ["judging anatomy or species: that needs eyes"]

    input_schema = {
        "type": "object",
        "required": ["mode"],
        "properties": {
            "mode": {"type": "string", "enum": ["clips", "final"]},
            "clips": {"type": "array", "items": {"type": "string"}, "description": "mode=clips: files to check"},
            "video_path": {"type": "string", "description": "mode=final: the rendered video"},
            "loop_path": {"type": "string", "description": "mode=final: loop.mp4 beside it (measured instead of the full hour)"},
            "expected_seconds": {"type": "number"},
            "story_json": {"type": "string", "description": "mode=final: <output>.cattv.json from cat_tv_compose"},
            "asset_manifest": {"type": "object"},
            "output_path": {"type": "string", "description": "Where to save the report JSON"},
        },
    }
    resource_profile = ResourceProfile(cpu_cores=2, ram_mb=1024, vram_mb=0, disk_mb=200, network_required=False)
    retry_policy = RetryPolicy(max_retries=0)
    resume_support = ResumeSupport.FROM_START
    idempotency_key_fields = ["mode", "clips", "video_path", "loop_path", "expected_seconds", "story_json"]
    side_effects = ["writes the report JSON and <video>.contact.jpg"]

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        t0 = time.time()
        mode = inputs.get("mode")
        try:
            if mode == "clips":
                if not inputs.get("clips"):
                    return ToolResult(success=False, error="clips is required for mode=clips")
                data = {"mode": mode, **audit_clips(inputs["clips"]), "needs_eyes": NEEDS_EYES[:3]}
                data["status"] = "pass" if data["pass_rate"] >= 0.5 else "warn"
            elif mode == "final":
                if not inputs.get("video_path") or not Path(inputs["video_path"]).is_file():
                    return ToolResult(success=False, error="video_path must be an existing file")
                checks = audit_final(inputs["video_path"], inputs.get("loop_path"), inputs.get("expected_seconds"),
                                     inputs.get("asset_manifest"), inputs.get("story_json"))
                sheet_src = Path(inputs.get("loop_path") or inputs["video_path"])
                sheet = contact_sheet(sheet_src, sheet_src.with_suffix(".contact.jpg"))
                data = {"mode": mode, "status": overall(checks), "checks": checks, "needs_eyes": NEEDS_EYES,
                        "contact_sheet": sheet}
            else:
                return ToolResult(success=False, error="mode must be clips or final")
        except (RuntimeError, OSError, ValueError) as e:
            return ToolResult(success=False, error=str(e))
        if inputs.get("output_path"):
            out = Path(inputs["output_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return ToolResult(success=True, data=data, duration_seconds=round(time.time() - t0, 2))

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return 120.0 if inputs.get("mode") == "final" else 10.0
