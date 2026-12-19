"""Audio story renderer, vertical or 16:9: narration carries the story, unrelated calm footage fills the screen.

The narration length is the master clock.  Background clips are cut into short
segments (default 3-5 s) that cycle through the supplied order until the voice
ends; a fixed call-to-action block stays on screen the whole time.  Each segment
is encoded once with the text already on it, then the segments are stream-copied
together, so an hour-long episode costs a single encode.

``cards`` put a still picture (a chapter cover) on screen where a chapter starts; it moves slowly so the
picture never freezes, and the narration can wait a moment before it.

Two steps share the same planner:

* ``plan_only: true``  -> returns the cut list and narration timing (edit stage)
* ``cuts: [...]``      -> renders exactly that cut list (compose stage)
"""

from __future__ import annotations

import json
import random
import re
import subprocess
import tempfile
import time
import wave
from concurrent.futures import ThreadPoolExecutor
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

SIZES = {"9:16": (1080, 1920), "16:9": (1920, 1080)}
OUT_W, OUT_H = SIZES["9:16"]
FPS = 30
SR = 48000
# Stock clips arrive with mixed colour tags. Segments are stream-copied together, so every one must carry
# the same H.264 header; otherwise decoders re-initialise (or glitch) at the joins.
COLOR = "format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
EDGE = 0.3                       # s skipped at both ends of a source clip (fades, camera shake)
TEXT_MAX_W = 950                 # px, keeps the text inside the 60 px side margins (vertical)
TEXT_MARGIN = 60
FONT_PATH = Path(__file__).resolve().parents[1] / "publishers" / "fonts" / "BeVietnamPro-ExtraBold.ttf"


# ------------------------------------------------------------------ planning
def plan_cuts(clips: list[dict[str, Any]], total_s: float, seg_min: float = 3.0, seg_max: float = 5.0,
              seed: int = 1, cards: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Cover ``total_s`` with segments, cycling ``clips`` in order.

    ``clips``: [{path, duration, focus_x?}].  A reused clip continues from where
    its previous segment stopped and wraps when it runs out, so a repeat does not
    show the same frames until the whole clip has been used.
    ``cards``: [{path, start, seconds}] still pictures that interrupt the footage.
    """
    if not clips:
        raise ValueError("no background clips")
    if not 0 < seg_min <= seg_max:
        raise ValueError("need 0 < segment_min <= segment_max")
    rnd = random.Random(seed)
    total = round(total_s * FPS)
    fmin = round(seg_min * FPS)
    cursor = [EDGE] * len(clips)
    cuts: list[dict[str, Any]] = []
    done, i = 0, 0

    def fill(end: int) -> None:
        nonlocal done, i
        while done < end:
            k = i % len(clips)
            c = clips[k]
            usable_end = max(c["duration"] - EDGE, 0.0)
            room = max(usable_end - EDGE, 0.0)
            if room * FPS < 15:
                raise ValueError(f"clip too short: {c['path']} ({c['duration']:.2f}s)")
            n = min(round(rnd.uniform(seg_min, seg_max) * FPS), int(room * FPS), end - done)
            unseen = int((usable_end - cursor[k]) * FPS + 1e-6)
            if fmin <= unseen < n:
                n = unseen                             # show the unseen rest before repeating anything
            left = end - done - n
            if 0 < left < fmin and n + left <= int(room * FPS):
                n += left                              # absorb a tail too short to be its own shot
            if cursor[k] + n / FPS > usable_end + 1e-6:
                cursor[k] = EDGE
            t = cursor[k]
            cuts.append({"id": f"bg_{i + 1:04d}", "source": str(c["path"]), "in_seconds": round(t, 3),
                         "out_seconds": round(t + n / FPS, 3), "frames": n, "focus_x": c.get("focus_x", 0.5)})
            cursor[k] = t + n / FPS
            done += n
            i += 1

    for j, card in enumerate(sorted(cards or [], key=lambda c: c["start"]), 1):
        at, n = round(card["start"] * FPS), round(card["seconds"] * FPS)
        if at < done or at + n > total:
            raise ValueError(f"card {card['path']} overlaps another card or runs past the end")
        fill(at)
        cuts.append({"id": f"card_{j:02d}", "source": str(card["path"]), "in_seconds": 0.0,
                     "out_seconds": round(n / FPS, 3), "frames": n, "still": True})
        done += n
    fill(total)
    return cuts


# ---------------------------------------------------------------------- text
def render_text_png(lines: list[str], path: Path, size: int = 66, y_ratio: float = 0.2,
                    color: str = "#FFE15A", frame: tuple[int, int] = (OUT_W, OUT_H),
                    align: str = "center") -> dict[str, Any]:
    """Full-frame transparent PNG with the fixed text block (outline + shadow, readable on any footage)."""
    from PIL import Image, ImageDraw, ImageFont

    fw, fh = frame
    max_w = TEXT_MAX_W if fw == OUT_W else fw - 2 * TEXT_MARGIN
    while True:
        font = ImageFont.truetype(str(FONT_PATH), size)
        widths = [font.getlength(t) for t in lines]
        if max(widths) <= max_w or size <= 36:
            break
        size -= 2
    img = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    stroke, lh, y = max(3, round(size * 0.09)), round(size * 1.3), round(fh * y_ratio)
    for i, (t, w) in enumerate(zip(lines, widths)):
        x = {"left": TEXT_MARGIN, "right": fw - TEXT_MARGIN - w}.get(align, (fw - w) / 2)
        d.text((x + 3, y + i * lh + 4), t, font=font, fill=(0, 0, 0, 150), stroke_width=stroke,
               stroke_fill=(0, 0, 0, 150))
        d.text((x, y + i * lh), t, font=font, fill=color, stroke_width=stroke, stroke_fill="black")
    img.save(path)
    return {"size": size, "y": y, "height": lh * len(lines), "max_width": round(max(widths)),
            "overflow": max(widths) > max_w}


# --------------------------------------------------------------------- audio
def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr.decode('utf-8', 'replace')[-600:]}")
    return r


def probe_duration(path: Path) -> float:
    r = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(r.stdout.decode().strip())


def join_narration(parts: list[str], out: Path, pause: float, tail: float,
                   pause_before: dict[int, float] | None = None) -> tuple[float, list[dict[str, Any]]]:
    """Join narration parts with pauses into a 48 kHz mono WAV. Returns (total seconds, per-part timing).

    ``pause_before``: part index -> its own silence before that part (chapter starts, also before part 0).
    """
    timing, before = [], pause_before or {}
    lead = round(before.get(0, 0) * SR)
    pos = lead
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"\0\0" * lead)
        for i, p in enumerate(parts):
            pcm = _run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(p), "-ac", "1", "-ar", str(SR),
                        "-f", "s16le", "-"]).stdout
            if not pcm:
                raise RuntimeError(f"no audio in {p}")
            n = len(pcm) // 2
            w.writeframes(pcm)
            timing.append({"source": str(p), "start_seconds": round(pos / SR, 3),
                           "end_seconds": round((pos + n) / SR, 3)})
            gap = round((before.get(i + 1, pause) if i < len(parts) - 1 else tail) * SR)
            w.writeframes(b"\0\0" * gap)
            pos += n + gap
    return pos / SR, timing


def _loudness(args: list[str], graph: str, target: float) -> dict[str, float]:
    r = _run(["ffmpeg", "-hide_banner", "-nostdin", *args, "-filter_complex",
              f"{graph}loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json[a]", "-map", "[a]", "-f", "null", "-"])
    m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr.decode("utf-8", "replace"))
    return {k: float(v) for k, v in json.loads(m[-1]).items() if k != "normalization_type"}


def mix_audio(voice: Path, out: Path, total: float, music: str | None, below: float,
              target: float) -> float | None:
    """Voice + optional looped music ducked under it, two-pass loudness normalised.

    Tracks are mastered at very different levels, so the music gain is computed: the part of the track that
    will be heard sits ``below`` LU under the voice, and speech pushes it down a little more.  Returns the gain in dB.
    """
    gain = None
    args = ["-i", str(voice)]
    if music:
        voice_i = _loudness(["-i", str(voice)], "[0:a]aformat=channel_layouts=stereo,", target)["input_i"]
        music_i = _loudness(["-stream_loop", "-1", "-t", f"{total:.3f}", "-i", str(music)],
                            "[0:a]aformat=channel_layouts=stereo,", target)["input_i"]
        gain = round(voice_i - below - music_i, 2)
        args += ["-stream_loop", "-1", "-i", str(music)]
        graph = (f"[1:a]aresample={SR},aformat=channel_layouts=stereo,volume={gain}dB,atrim=0:{total:.3f},"
                 f"afade=t=in:d=1.0,afade=t=out:st={max(total - 2, 0):.3f}:d=2[m];"
                 f"[0:a]aformat=channel_layouts=stereo,asplit[v][k];"
                 f"[m][k]sidechaincompress=threshold=0.05:ratio=2:attack=20:release=400[d];"
                 f"[v][d]amix=inputs=2:duration=first:normalize=0,")
    else:
        graph = "[0:a]aformat=channel_layouts=stereo,"
    m = _loudness(args, graph, target)
    _run(["ffmpeg", "-v", "error", "-y", "-nostdin", *args, "-filter_complex",
          f"{graph}loudnorm=I={target}:TP=-1.5:LRA=11:linear=true:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']},"
          f"aresample={SR}[a]",
          "-map", "[a]", "-t", f"{total:.3f}", "-c:a", "aac", "-b:a", "192k", str(out)])
    return gain


# ---------------------------------------------------------------------- tool
class AudioStoryCompose(BaseTool):
    name = "audio_story_compose"
    version = "0.1.0"
    tier = ToolTier.CORE
    capability = "video_post"
    provider = "ffmpeg"
    stability = ToolStability.EXPERIMENTAL
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.SEEDED

    dependencies = ["cmd:ffmpeg"]
    install_instructions = "Install FFmpeg: https://ffmpeg.org/download.html. Pillow draws the text."
    agent_skills = ["ffmpeg"]
    capabilities = ["audio_story_layout", "background_loop", "fixed_cta_overlay", "music_ducking"]
    best_for = ["narrated fiction / audiobook episodes over calm unrelated footage (baking, cleaning, ASMR)"]
    not_good_for = ["footage that must match the words (use documentary-montage or animated-explainer)"]

    input_schema = {
        "type": "object",
        "required": ["narration_parts"],
        "properties": {
            "narration_parts": {"type": "array", "minItems": 1, "items": {"type": "string"},
                                "description": "Narration audio files in reading order (one per paragraph)"},
            "clips": {"type": "array", "items": {"type": "object", "required": ["path"], "properties": {
                "path": {"type": "string"},
                "focus_x": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5,
                            "description": "Horizontal centre of the 9:16 crop on a landscape clip"}}},
                      "description": "Background clips in viewing order; the first one is the opening shot"},
            "cuts": {"type": "array", "items": {"type": "object"},
                     "description": "Cut list from a plan_only call; rendered as given instead of planning from clips"},
            "aspect": {"type": "string", "enum": list(SIZES), "default": "9:16",
                       "description": "16:9 for the full story on YouTube; give landscape clips"},
            "cards": {"type": "array", "items": {"type": "object", "required": ["path", "before_part"], "properties": {
                "path": {"type": "string", "description": "Picture in the output aspect, e.g. the episode cover"},
                "before_part": {"type": "integer", "minimum": 0, "description": "Index of the narration part it opens"},
                "pause": {"type": "number", "default": 1.6, "description": "Silence before that part"}}},
                      "description": "Chapter cards: still pictures with a slow zoom, without the fixed text"},
            "card_seconds": {"type": "number", "default": 5.0},
            "plan_only": {"type": "boolean", "default": False},
            "output_path": {"type": "string", "description": "Required unless plan_only"},
            "fixed_text": {"type": "array", "items": {"type": "string"}, "maxItems": 3,
                           "description": "CTA lines kept on screen for the whole video"},
            "text_y": {"type": "number", "default": 0.2, "minimum": 0.03, "maximum": 0.9},
            "text_size": {"type": "integer", "default": 66, "minimum": 30},
            "text_align": {"type": "string", "enum": ["left", "center", "right"], "default": "center"},
            "text_color": {"type": "string", "default": "#FFE15A"},
            "pause_seconds": {"type": "number", "default": 0.35, "description": "Silence between narration parts"},
            "tail_seconds": {"type": "number", "default": 0.8},
            "segment_min": {"type": "number", "default": 3.0},
            "segment_max": {"type": "number", "default": 5.0},
            "music_path": {"type": "string"},
            "music_below_voice": {"type": "number", "default": 16, "minimum": 6, "maximum": 40,
                                  "description": "How many LU the music sits under the voice, whatever the track's own level"},
            "loudness": {"type": "number", "default": -14, "description": "Integrated LUFS target"},
            "seed": {"type": "integer", "default": 1, "description": "Change per episode so cuts differ"},
            "crf": {"type": "integer", "default": 20},
            "workers": {"type": "integer", "default": 3, "minimum": 1, "maximum": 8},
        },
    }

    resource_profile = ResourceProfile(cpu_cores=4, ram_mb=2048, vram_mb=0, disk_mb=4000, network_required=False)
    retry_policy = RetryPolicy(max_retries=1, retryable_errors=["FFmpeg error"])
    resume_support = ResumeSupport.FROM_START
    idempotency_key_fields = ["narration_parts", "clips", "cuts", "cards", "card_seconds", "aspect", "fixed_text", "text_y",
                              "text_size", "text_align", "text_color",
                              "pause_seconds", "tail_seconds", "segment_min", "segment_max", "music_path",
                              "music_below_voice", "loudness", "seed", "crf"]
    side_effects = ["writes the finished video and <output>.story.json"]
    user_visible_verification = [
        "Contact sheet the output: CTA readable on every shot, no foreign burned-in text, no face centred in frame",
        "Listen to the first 10 s and every join between narration parts",
    ]

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        t0 = time.time()
        parts = [str(p) for p in inputs.get("narration_parts") or []]
        plan_only = bool(inputs.get("plan_only"))
        if not parts:
            return ToolResult(success=False, error="narration_parts is required")
        if not plan_only and not inputs.get("output_path"):
            return ToolResult(success=False, error="output_path is required unless plan_only")
        if not inputs.get("cuts") and not inputs.get("clips"):
            return ToolResult(success=False, error="Give clips (to plan) or cuts (to render a plan)")
        sources = [c["path"] for c in inputs.get("clips") or []] + [c["source"] for c in inputs.get("cuts") or []]
        music = inputs.get("music_path")
        cards = inputs.get("cards") or []
        sources += [c["path"] for c in cards]
        aspect = inputs.get("aspect") or "9:16"
        if aspect not in SIZES:
            return ToolResult(success=False, error=f"aspect must be one of {list(SIZES)}")
        W, H = SIZES[aspect]
        if any(not 0 <= c["before_part"] < len(parts) for c in cards):
            return ToolResult(success=False, error="cards: before_part is outside narration_parts")
        missing = sorted({str(p) for p in parts + sources + ([music] if music else []) if not Path(p).is_file()})
        if missing:
            return ToolResult(success=False, error=f"Files not found: {', '.join(missing[:5])}")

        try:
            with tempfile.TemporaryDirectory(prefix="audio_story_") as td:
                tmp = Path(td)
                voice = tmp / "voice.wav"
                total, timing = join_narration(parts, voice, float(inputs.get("pause_seconds", 0.35)),
                                               float(inputs.get("tail_seconds", 0.8)),
                                               {c["before_part"]: float(c.get("pause", 1.6)) for c in cards})
                cuts = inputs.get("cuts")
                if cuts:
                    cuts = [{**c, "frames": round((c["out_seconds"] - c["in_seconds"]) * FPS)} for c in cuts]
                    planned = sum(c["frames"] for c in cuts) / FPS
                    if abs(planned - total) > 0.2:
                        return ToolResult(success=False, error=(
                            f"cuts cover {planned:.2f}s but the narration is {total:.2f}s; plan again with plan_only"))
                else:
                    clips = [{**c, "duration": probe_duration(Path(c["path"]))} for c in inputs["clips"]]
                    cuts = plan_cuts(clips, total, float(inputs.get("segment_min", 3.0)),
                                     float(inputs.get("segment_max", 5.0)), int(inputs.get("seed", 1)),
                                     [{"path": c["path"], "seconds": float(inputs.get("card_seconds", 5.0)),
                                       "start": timing[c["before_part"] - 1]["end_seconds"] + 0.2
                                       if c["before_part"] else 0.0} for c in cards])
                plan = {"total_duration_seconds": round(total, 3), "narration": timing, "cuts": cuts,
                        "distinct_clips": len({c["source"] for c in cuts})}
                if plan_only:
                    return ToolResult(success=True, data=plan, duration_seconds=round(time.time() - t0, 2))

                out = Path(inputs["output_path"])
                out.parent.mkdir(parents=True, exist_ok=True)
                lines = [t.strip() for t in inputs.get("fixed_text") or [] if t.strip()]
                png, text_info = None, None
                if lines:
                    png = tmp / "text.png"
                    text_info = render_text_png(lines, png, y_ratio=float(inputs.get("text_y", 0.2)),
                                                color=inputs.get("text_color", "#FFE15A"), frame=(W, H),
                                                size=int(inputs.get("text_size", 66)),
                                                align=inputs.get("text_align", "center"))

                def encode(job: tuple[int, dict[str, Any]]) -> Path:
                    i, c = job
                    seg = tmp / f"seg_{i:05d}.mp4"
                    fx = float(c.get("focus_x", 0.5))
                    g = (f"[0:v]fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos"
                         ":out_color_matrix=bt709:out_range=tv,"
                         f"crop={W}:{H}:x='min(max(iw*{fx}-{W / 2},0),iw-{W})':y=(ih-{H})/2,"
                         "setsar=1")
                    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", "-ss", f"{c['in_seconds']:.3f}",
                           "-i", str(c["source"])]
                    if c.get("still"):                 # zoom on a 2x picture, or the slow move trembles
                        n = c["frames"]
                        cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", str(c["source"])]
                        g = (f"[0:v]scale={2 * W}:{2 * H}:force_original_aspect_ratio=increase:flags=lanczos"
                             f":out_color_matrix=bt709:out_range=tv,crop={2 * W}:{2 * H},"
                             f"zoompan=z='1+0.05*on/{n}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d={n}:s={W}x{H}:fps={FPS},"
                             "setsar=1")
                    elif png:
                        cmd += ["-i", str(png)]
                        g += "[b];[b][1:v]overlay=0:0:format=yuv420"
                    cmd += ["-filter_complex", g + f",{COLOR}[v]", "-map", "[v]", "-an",
                            "-frames:v", str(c["frames"]), "-c:v", "libx264", "-preset", "fast",
                            "-crf", str(inputs.get("crf", 20)), "-r", str(FPS), "-video_track_timescale", "15360",
                            str(seg)]
                    _run(cmd)
                    return seg

                with ThreadPoolExecutor(int(inputs.get("workers", 3))) as ex:
                    segs = list(ex.map(encode, enumerate(cuts)))
                lst = tmp / "segs.txt"
                lst.write_text("".join(f"file '{s}'\n" for s in segs), encoding="utf-8")
                audio = tmp / "mix.m4a"
                gain = mix_audio(voice, audio, total, music, float(inputs.get("music_below_voice", 16)),
                                 float(inputs.get("loudness", -14)))
                _run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(lst),
                      "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c", "copy", "-movflags", "+faststart",
                      str(out)])
        except (RuntimeError, ValueError, OSError) as e:
            return ToolResult(success=False, error=str(e))

        actual = probe_duration(out)
        report = {"output": str(out), "resolution": f"{W}x{H}", "fps": FPS,
                  "duration_seconds": round(actual, 3), "fixed_text": text_info,
                  "music": {"path": str(music), "gain_db": gain} if music else None, **plan}
        rp = Path(str(out) + ".story.json")
        rp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return ToolResult(success=True, data={**report, "report": str(rp)}, artifacts=[str(out), str(rp)],
                          duration_seconds=round(time.time() - t0, 2))

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return 60.0
