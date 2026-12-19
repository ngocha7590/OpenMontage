"""Measured quality audit for the audio-story pipeline.

``mode: narration``  before rendering: does the voice say what the script says?
``mode: final``      after rendering: words again, plus picture, sound, cut plan and licences.

Every check returns pass | warn | fail | skipped.  A skipped check is never
counted as a pass: the audit status becomes ``incomplete`` so a missing
transcriber cannot hide a misread name.  What a machine cannot judge (foreign
text in the footage, faces, bad crops) is listed in ``needs_eyes`` next to a
contact sheet.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
import unicodedata
from pathlib import Path
from statistics import median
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

NEEDS_EYES = [
    "No text, logo or watermark from another channel in the footage",
    "No face as the subject; the subject survives the crop",
    "On-screen line readable on the lightest and the darkest shots",
]


# ------------------------------------------------------------------ words
_DIGITS = "khong mot hai ba bon nam sau bay tam chin".split()


def _read_number(n: int) -> str:
    """0-999,999,999 the way Vietnamese narration says it, close enough to count words."""
    if n >= 1000:
        for size, name in ((10**6, "trieu"), (10**3, "nghin")):
            if n >= size:
                rest = n % size
                return f"{_read_number(n // size)} {name}" + (f" {_read_number(rest)}" if rest else "")
    if n >= 100:
        rest = n % 100
        return f"{_DIGITS[n // 100]} tram" + (f" {'le ' if rest < 10 else ''}{_read_number(rest)}" if rest else "")
    if n >= 20:
        return f"{_DIGITS[n // 10]} muoi" + (f" {_DIGITS[n % 10]}" if n % 10 else "")
    return _DIGITS[n] if n < 10 else "muoi" + (f" {_DIGITS[n - 10]}" if n > 10 else "")


def tokens(text: str) -> list[str]:
    """Lower-case words without diacritics (speech-to-text often gets a tone wrong; that is not a misread).

    Speech-to-text writes "999" where the script spells the number out, so digits are read back into words.
    """
    text = re.sub(r"(?<=\d)[.,](?=\d{3}(?!\d))", "", text)
    text = re.sub(r"\d{1,9}", lambda m: f" {_read_number(int(m.group()))} ", text)
    t = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))
    return re.findall(r"\w+", t.replace("đ", "d"))


def adjacent_repeats(words: list[str], max_n: int = 6) -> list[str]:
    """Phrases of 2..max_n words said twice in a row."""
    out, i = [], 0
    while i < len(words):
        for n in range(max_n, 1, -1):
            a = words[i:i + n]
            if len(a) == n and a == words[i + n:i + 2 * n]:
                out.append(" ".join(a))
                i += n - 1
                break
        i += 1
    return out


def compare_words(script: str, heard: str) -> dict[str, Any]:
    s, h = tokens(script), tokens(heard)
    rs, rh = adjacent_repeats(s), adjacent_repeats(h)
    # A phrase that was really said twice makes the recording longer than the script. Without extra words it is
    # two similar phrases that only sound alike ("nữ sinh hỏi: Xin hỏi anh").
    extra = len(h) - len(s)
    said_twice = [p for p in rh if extra >= len(p.split()) - 1] if len(rh) > len(rs) else []
    return {"script_words": len(s), "heard_words": len(h), "repeats": said_twice,
            "count_off": abs(len(s) - len(h)) > max(2, round(0.10 * len(s)))}


def check(cid: str, status: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {"id": cid, "status": status, "detail": detail, **extra}


def overall(checks: list[dict[str, Any]]) -> str:
    s = {c["status"] for c in checks}
    return "fail" if "fail" in s else "incomplete" if "skipped" in s else "warn" if "warn" in s else "pass"


# --------------------------------------------------------------- measuring
def _ff(args: list[str]) -> str:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", *args], capture_output=True)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {err[-400:]}")
    return err


def _probe(path: Path) -> dict[str, Any]:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"cannot read {path}: {r.stderr[-200:]}")
    return json.loads(r.stdout)


def audio_levels(path: Path, silence_s: float) -> dict[str, Any]:
    err = _ff(["-i", str(path), "-vn", "-af", f"silencedetect=n=-50dB:d={silence_s},ebur128=peak=true",
               "-f", "null", "-"])
    tail = err[err.rfind("Summary:"):]
    num = lambda key: float(m.group(1)) if (m := re.search(key + r":\s+(-?[\d.]+|-inf)", tail)) else float("-inf")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    return {"lufs": num("I"), "peak": num("Peak"), "silences": starts}


def picture_faults(path: Path) -> dict[str, list[float]]:
    err = _ff(["-i", str(path), "-an", "-vf", "scale=180:-2,blackdetect=d=0.1:pix_th=0.05,freezedetect=n=-60dB:d=3",
               "-f", "null", "-"])
    return {"black": [float(x) for x in re.findall(r"black_start:([\d.]+)", err)],
            "frozen": [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", err)]}


def colour_tags(path: Path) -> set[str]:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-skip_frame", "nokey", "-show_entries",
                        "frame=color_range,color_space,color_primaries,color_transfer", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    return {t.strip(",") for t in r.stdout.split()}


# ------------------------------------------------------------- check groups
def narration_checks(sections: list[dict[str, Any]], heard: dict[str, str] | None, why_not: str,
                     durations: dict[str, float]) -> list[dict[str, Any]]:
    out = []
    if heard is None:
        out.append(check("words", "skipped", f"Words were not compared with the script: {why_not}"))
    else:
        bad = 0
        for s in sections:
            c = compare_words(s["text"], heard.get(s["id"], ""))
            if c["repeats"]:
                out.append(check("repeated_phrase", "fail", f"said twice: {', '.join(c['repeats'])}", section=s["id"]))
            elif c["count_off"]:
                out.append(check("word_count", "fail", f"script has {c['script_words']} words, heard "
                                 f"{c['heard_words']}", section=s["id"], heard=heard.get(s["id"], "")))
            bad += bool(c["repeats"] or c["count_off"])
        if not bad:
            out.append(check("words", "pass", f"{len(sections)} sections: no repeated phrase, no missing words"))
    pace = {s["id"]: len(tokens(s["text"])) / durations[s["id"]] * 60 for s in sections
            if durations.get(s["id"]) and len(tokens(s["text"])) >= 8}
    if pace:
        mid = median(pace.values())
        odd = {k: round(v) for k, v in pace.items() if not 0.78 <= v / mid <= 1.28}
        out.append(check("pace", "warn" if odd else "pass",
                         f"median {mid:.0f} words/min" + (f"; unusual: {odd}" if odd else "")))
    short = [s["id"] for s in sections if len(tokens(s["text"])) < 6]
    if short:
        out.append(check("short_lines", "warn", "under six words, often misread alone; listen to them or voice them "
                         f"with the sentence before: {', '.join(short)}"))
    return out


def cut_checks(report: dict[str, Any]) -> list[dict[str, Any]]:
    cuts, total = report["cuts"], report["total_duration_seconds"]
    out = []
    twins = [b["id"] for a, b in zip(cuts, cuts[1:]) if a["source"] == b["source"]]
    out.append(check("neighbour_shots", "fail" if twins else "pass",
                     f"same clip twice in a row at {twins}" if twins else "no clip follows itself"))
    used: dict[str, list[tuple[float, float]]] = {}
    again = 0.0
    for c in cuts:
        a, b = c["in_seconds"], c["out_seconds"]
        again += sum(max(0.0, min(b, y) - max(a, x)) for x, y in used.get(c["source"], []))
        used.setdefault(c["source"], []).append((a, b))
    share = again / total
    out.append(check("reused_footage", "warn" if share > 0.35 else "pass",
                     f"{share:.0%} of the runtime shows frames already seen; {len(used)} distinct clips"))
    text = report.get("fixed_text")
    if text:
        out.append(check("fixed_text", "fail" if text.get("overflow") else "pass",
                         f"{text['size']} px, widest line {text['max_width']} px"))
    return out


def rights_checks(manifest: dict[str, Any] | None, brief: dict[str, Any] | None) -> list[dict[str, Any]]:
    out = []
    if manifest is None:
        out.append(check("licences", "skipped", "no asset_manifest given"))
    else:
        need = [a for a in manifest.get("assets", []) if a["type"] in ("video", "music")]
        gaps = [a["id"] for a in need if not a.get("license") or not a.get("original_url")]
        out.append(check("licences", "fail" if gaps else "pass",
                         f"licence or source link missing: {', '.join(gaps[:10])}" if gaps
                         else f"{len(need)} clips and tracks have a licence and a source link"))
    if brief is not None:
        meta = brief.get("metadata") or {}
        ok = meta.get("rights_confirmed") is True
        out.append(check("story_rights", "pass" if ok else "warn", meta.get("rights") or "story rights not stated"))
    return out


def draft_final_review(video: str, checks: list[dict[str, Any]], info: dict[str, Any], status: str) -> dict[str, Any]:
    """Schema-valid final_review filled from measurements. The visual part stays open until somebody looks."""
    by = lambda *ids: [f"{c['id']}: {c['detail']}" for c in checks if c["id"] in ids and c["status"] != "pass"]
    failed = lambda *ids: any(c["id"] in ids and c["status"] == "fail" for c in checks)
    return {
        "version": "1.0", "output_path": video,
        "status": "revise",
        "checks": {
            "technical_probe": {"valid_container": True, "duration_seconds": info["duration"],
                                "resolution": info["resolution"], "fps": info["fps"], "has_audio": info["has_audio"],
                                "codec": info["codec"], "file_size_bytes": info["size"],
                                "issues": by("format", "length", "colour")},
            "visual_spotcheck": {"frames_sampled": info["frames_sampled"], "frame_paths": [info["contact_sheet"]],
                                 "black_frames_detected": failed("black_frames"),
                                 "issues": by("black_frames", "frozen_picture", "neighbour_shots", "reused_footage",
                                              "fixed_text") + [f"needs eyes: {x}" for x in NEEDS_EYES]},
            "audio_spotcheck": {"narration_present": info["has_audio"], "music_present": info["music"],
                                "unexpected_silence": bool(by("silence")),
                                "clipping_detected": failed("true_peak"),
                                "issues": by("loudness", "true_peak", "silence", "words", "repeated_phrase",
                                             "word_count", "pace", "short_lines")},
            "promise_preservation": {"renderer_family_used": "documentary-montage", "render_runtime_used": "ffmpeg",
                                     "runtime_swap_detected": False, "issues": by("licences", "story_rights")},
            "subtitle_check": {"subtitles_expected": False, "subtitles_present": False, "issues": []},
        },
        "metadata": {"audit_status": status, "draft": "Set status to pass only after the contact sheet was looked at"},
    }


# ---------------------------------------------------------------------- tool
class AudioStoryAudit(BaseTool):
    name = "audio_story_audit"
    version = "0.1.0"
    tier = ToolTier.CORE
    capability = "analysis"
    provider = "openmontage"
    stability = ToolStability.EXPERIMENTAL
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.DETERMINISTIC

    dependencies = ["cmd:ffmpeg"]
    install_instructions = ("FFmpeg is required. The word check also needs a speech-to-text engine: "
                            "pip install faster-whisper (local, free). Without it the audit ends as 'incomplete'.")
    agent_skills = ["ffmpeg", "speech-to-text"]
    capabilities = ["narration_audit", "render_audit", "licence_audit"]
    best_for = ["finding misread, repeated or dropped words and render faults in audio-story episodes"]

    input_schema = {
        "type": "object",
        "required": ["mode", "sections"],
        "properties": {
            "mode": {"type": "string", "enum": ["narration", "final"]},
            "sections": {"type": "array", "minItems": 1, "items": {
                "type": "object", "required": ["id", "text", "audio"], "properties": {
                    "id": {"type": "string"},
                    "text": {"type": "string", "description": "Exactly the text that was voiced"},
                    "audio": {"type": "string"}}},
                         "description": "Script sections in reading order with their narration file"},
            "video_path": {"type": "string", "description": "final mode: the render; <video>.story.json must exist"},
            "asset_manifest": {"type": "object"},
            "brief": {"type": "object"},
            "language": {"type": "string", "default": "vi"},
            "model_size": {"type": "string", "default": "small",
                           "description": "Whisper size; doubtful sections are heard again alone before they fail"},
            "transcripts": {"type": "object", "description": "Section id -> text from another speech-to-text engine; "
                                                             "replaces the built-in transcription"},
            "loudness": {"type": "number", "default": -14},
            "output_path": {"type": "string", "description": "JSON report path"},
        },
    }

    resource_profile = ResourceProfile(cpu_cores=4, ram_mb=3000, vram_mb=0, disk_mb=500, network_required=False)
    retry_policy = RetryPolicy(max_retries=0)
    resume_support = ResumeSupport.FROM_START
    idempotency_key_fields = ["mode", "sections", "video_path", "language", "model_size", "loudness"]
    side_effects = ["writes the JSON report", "final mode: writes <video>.contact.jpg"]
    user_visible_verification = ["Open the contact sheet and go through needs_eyes"]

    # ---- speech to text
    @staticmethod
    def _transcribe(path: Path, inputs: dict[str, Any], out_dir: Path) -> tuple[list[dict] | None, str]:
        from tools.analysis.transcriber import Transcriber
        r = Transcriber().execute({"input_path": str(path), "language": inputs.get("language", "vi"),
                                   "model_size": inputs.get("model_size", "small"), "output_dir": str(out_dir)})
        return (r.data["word_timestamps"], "") if r.success else (None, r.error or "transcription failed")

    def _hear(self, source: Path, timing: list[dict], sections: list[dict], inputs: dict, tmp: Path
              ) -> tuple[dict[str, str] | None, str]:
        """One pass over the whole file, words assigned to sections by time, doubtful sections heard again alone."""
        words, err = self._transcribe(source, inputs, tmp)
        if words is None:
            return None, err
        heard = {s["id"]: [] for s in sections}
        edges = [t["start_seconds"] for t in timing[1:]] + [float("inf")]
        for w in words:
            mid = (w["start"] + w["end"]) / 2
            k = next(i for i, e in enumerate(edges) if mid < e - 0.15 or e == float("inf"))
            heard[sections[k]["id"]].append(w["word"])
        text = {k: "".join(v).strip() for k, v in heard.items()}
        for s in sections:
            c = compare_words(s["text"], text[s["id"]])
            if c["repeats"] or c["count_off"]:
                again, _ = self._transcribe(Path(s["audio"]), inputs, tmp)
                if again is not None:
                    text[s["id"]] = "".join(w["word"] for w in again).strip()
        return text, ""

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        from tools.video.audio_story_compose import join_narration, probe_duration

        t0 = time.time()
        mode, sections = inputs.get("mode"), inputs.get("sections") or []
        if mode not in ("narration", "final") or not sections:
            return ToolResult(success=False, error="mode (narration|final) and sections are required")
        video = Path(inputs["video_path"]) if inputs.get("video_path") else None
        if mode == "final":
            if not video or not video.is_file():
                return ToolResult(success=False, error=f"final mode needs an existing video_path (got {video})")
            rp = Path(str(video) + ".story.json")
            if not rp.is_file():
                return ToolResult(success=False, error=f"{rp} not found; render with audio_story_compose")
            report = json.loads(rp.read_text(encoding="utf-8"))
            if len(report["narration"]) != len(sections):
                return ToolResult(success=False, error=(
                    f"the render has {len(report['narration'])} narration parts, sections has {len(sections)}"))
        missing = [s["id"] for s in sections if not Path(s["audio"]).is_file()]
        if missing:
            checks = [check("files", "fail", f"no narration file for {', '.join(missing)}")]
            return self._finish(inputs, mode, checks, {}, t0)

        checks: list[dict[str, Any]] = []
        extra: dict[str, Any] = {}
        try:
            with tempfile.TemporaryDirectory(prefix="audio_story_audit_") as td:
                tmp = Path(td)
                durations = {s["id"]: probe_duration(Path(s["audio"])) for s in sections}
                heard, why = inputs.get("transcripts"), ""
                if heard is None:
                    if mode == "final":
                        source, timing = video, report["narration"]
                    else:
                        source = tmp / "voice.wav"
                        _, timing = join_narration([s["audio"] for s in sections], source, 0.6, 0.5)
                    heard, why = self._hear(source, timing, sections, inputs, tmp)
            checks += narration_checks(sections, heard, why, durations)
            if mode == "final":
                checks += self._render_checks(video, report, float(inputs.get("loudness", -14)), extra)
                checks += cut_checks(report)
                checks += rights_checks(inputs.get("asset_manifest"), inputs.get("brief"))
                extra["final_review"] = draft_final_review(str(video), checks, extra["info"], overall(checks))
        except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
            return ToolResult(success=False, error=str(e))
        return self._finish(inputs, mode, checks, extra, t0)

    @staticmethod
    def _render_checks(video: Path, report: dict[str, Any], target: float, extra: dict[str, Any]
                       ) -> list[dict[str, Any]]:
        p = _probe(video)
        v = next(s for s in p["streams"] if s["codec_type"] == "video")
        has_audio = any(s["codec_type"] == "audio" for s in p["streams"])
        n, _, d = v["r_frame_rate"].partition("/")
        fps, dur = float(n) / float(d or 1), float(p["format"]["duration"])
        out = [check("format", "pass" if (v["width"], v["height"]) in ((1080, 1920), (1920, 1080))
                     and f"{v['width']}x{v['height']}" == report.get("resolution") and has_audio else "fail",
                     f"{v['width']}x{v['height']}, {fps:g} fps, audio {'yes' if has_audio else 'missing'}")]
        gap = abs(dur - report["total_duration_seconds"])
        out.append(check("length", "pass" if gap <= 0.2 else "fail",
                         f"{dur:.2f}s, narration {report['total_duration_seconds']:.2f}s"))
        tags = colour_tags(video)
        out.append(check("colour", "pass" if len(tags) == 1 else "fail",
                         "one colour format throughout" if len(tags) == 1 else f"mixed colour formats: {sorted(tags)}"))
        if has_audio:
            a = audio_levels(video, 1.5)
            out.append(check("loudness", "pass" if abs(a["lufs"] - target) <= 1 else "fail", f"{a['lufs']} LUFS"))
            out.append(check("true_peak", "pass" if a["peak"] <= -1 else "fail", f"{a['peak']} dBTP"))
            out.append(check("silence", "warn" if a["silences"] else "pass",
                             f"silence over 1.5s at {a['silences']}" if a["silences"] else "no silence over 1.5s"))
        pic = picture_faults(video)
        out.append(check("black_frames", "fail" if pic["black"] else "pass",
                         f"black at {pic['black']}" if pic["black"] else "none"))
        out.append(check("frozen_picture", "warn" if pic["frozen"] else "pass",
                         f"no movement for 3s at {pic['frozen']}" if pic["frozen"] else "none"))
        sheet = Path(str(video) + ".contact.jpg")
        cols, frames = 12, max(4, min(96, round(dur / 4)))
        _ff(["-v", "error", "-y", "-i", str(video), "-vf",
             f"fps={frames}/{dur:.3f},scale=160:-2,tile={cols}x{-(-frames // cols)}", "-frames:v", "1", str(sheet)])
        extra["contact_sheet"] = str(sheet)
        extra["info"] = {"duration": round(dur, 2), "resolution": f"{v['width']}x{v['height']}", "fps": fps,
                         "has_audio": has_audio, "codec": v["codec_name"], "size": int(p["format"]["size"]),
                         "frames_sampled": frames, "contact_sheet": str(sheet), "music": bool(report.get("music"))}
        return out

    @staticmethod
    def _finish(inputs: dict, mode: str, checks: list[dict], extra: dict, t0: float) -> ToolResult:
        data = {"mode": mode, "status": overall(checks), "checks": checks,
                "needs_eyes": NEEDS_EYES if mode == "final" else [], **extra}
        arts = []
        if inputs.get("output_path"):
            out = Path(inputs["output_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            arts.append(str(out))
        if extra.get("contact_sheet"):
            arts.append(extra["contact_sheet"])
        return ToolResult(success=True, data=data, artifacts=arts, duration_seconds=round(time.time() - t0, 2))

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return 120.0
