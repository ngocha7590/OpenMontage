"""Cat TV renderer: AI-generated clips of birds and squirrels become one seamless 1080p60 loop, repeated to the target length.

The picture has no story and no words, so nothing is timed to a voice.  The job is cheap by design:

* every clip is encoded **once** (scaled to 1920x1080, brought to 60 fps) into a segment;
* the segments are stream-copied together into one loop of ``loop_seconds`` (10-20 min);
* the loop is stream-copied ``repeat`` times into the final file, so an hour costs one loop of encoding.

The sound bed (bird song, wind, leaves) is looped to the loop length with a cross-faded seam, normalised
to the target loudness, and muxed once into the loop, so the repeats join without a click.

Two steps share the same planner:

* ``plan_only: true``  -> returns the cut list and the loop/final timing (edit stage)
* ``cuts: [...]``      -> renders exactly that cut list (compose stage)
"""

from __future__ import annotations

import json
import math
import random
import re
import subprocess
import tempfile
import time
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

OUT_W, OUT_H = 1920, 1080
FPS = 60
SR = 48000
LOOP_MIN_S, LOOP_MAX_S = 600.0, 1200.0     # 10-20 min
SAMPLE_MIN_S = 30.0                        # the idea-stage sample may be as short as this
TOTAL_MAX_S = 3600.0                       # PLAN-05: one hour at most
SEAM_S = 2.0                               # audio cross-fade at the loop seam
EDGE = 0.2                                 # s skipped at both ends of a source clip (first/last frames wobble)
# Segments are stream-copied together: every one must carry the same H.264 header.
COLOR = "format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
INTERPOLATION = {
    "blend": "framerate=fps={fps}:interp_start=0:interp_end=255:scene=100",      # fast, mild ghosting on quick motion
    "mci": "minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1",  # motion-compensated, slow
    "none": "fps={fps}",                                                          # duplicate frames, judder at 24->60
}


# ------------------------------------------------------------------ planning
def plan_cuts(clips: list[dict[str, Any]], loop_s: float, seed: int = 1) -> list[dict[str, Any]]:
    """Cover ``loop_s`` with whole clips, shuffled so neighbours differ, repeating only when the pool runs out.

    ``clips``: [{path, duration}].  A clip shorter than the room left is used whole (minus EDGE at both ends);
    the last cut is trimmed to land on a frame boundary.  A clip is not reused before every other clip was used.
    """
    if not clips:
        raise ValueError("no clips")
    rnd = random.Random(seed)
    total = round(loop_s * FPS)
    cuts: list[dict[str, Any]] = []
    done, last, order = 0, None, []
    while done < total:
        if not order:
            order = list(range(len(clips)))
            rnd.shuffle(order)
            if len(order) > 1 and clips[order[0]]["path"] == last:     # no clip twice in a row across rounds
                order.append(order.pop(0))
        c = clips[order.pop(0)]
        room = max(c["duration"] - 2 * EDGE, 0.0)
        n = min(int(room * FPS), total - done)
        if n < FPS // 2:
            if len(clips) == 1:
                raise ValueError(f"clip too short: {c['path']} ({c['duration']:.2f}s)")
            continue
        left = total - done - n
        if 0 < left < FPS:                       # a sliver of under 1 s would be its own shot
            n = min(n + left, int(room * FPS)) if n + left <= int(room * FPS) else n - (FPS - left)
        cuts.append({"id": f"clip_{len(cuts) + 1:04d}", "source": str(c["path"]), "in_seconds": EDGE,
                     "out_seconds": round(EDGE + n / FPS, 3), "frames": n})
        done += n
        last = c["path"]
    return cuts


# --------------------------------------------------------------------- utils
def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {r.stderr.decode('utf-8', 'replace')[-600:]}")
    return r


def probe_duration(path: Path) -> float:
    r = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(r.stdout.decode().strip())


def _loudness(args: list[str], graph: str, target: float) -> dict[str, float]:
    r = _run(["ffmpeg", "-hide_banner", "-nostdin", *args, "-filter_complex",
              f"{graph}loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json[a]", "-map", "[a]", "-f", "null", "-"])
    m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr.decode("utf-8", "replace"))
    return {k: float(v) for k, v in json.loads(m[-1]).items() if k != "normalization_type"}


def build_loop_audio(src: Path, out: Path, loop_s: float, target: float) -> dict[str, float]:
    """Sound bed of exactly ``loop_s`` seconds whose end fades into its start, normalised to ``target`` LUFS.

    The source is repeated until it covers ``loop_s + SEAM_S``; the extra tail is cross-faded over the head, so
    playing the result on repeat has no click and no dip.
    """
    need = loop_s + SEAM_S
    src_s = probe_duration(src)
    if src_s < 2 * SEAM_S + 1:
        raise ValueError(f"sound bed too short ({src_s:.1f}s); give at least {2 * SEAM_S + 1:.0f} s")
    long_args = ["-stream_loop", str(max(math.ceil(need / src_s) - 1, 0)), "-t", f"{need:.3f}", "-i", str(src)]
    pre = f"[0:a]aresample={SR},aformat=channel_layouts=stereo,"
    seam = (f"asplit[a][b];[a]atrim=0:{loop_s:.3f},asetpts=PTS-STARTPTS[body];"
            f"[b]atrim={loop_s:.3f}:{need:.3f},asetpts=PTS-STARTPTS,afade=t=out:d={SEAM_S}[tail];"
            f"[body]afade=t=in:d={SEAM_S}[head];[head][tail]amix=inputs=2:duration=first:normalize=0,")
    graph = pre + seam
    m = _loudness(long_args, graph, target)
    _run(["ffmpeg", "-v", "error", "-y", "-nostdin", *long_args, "-filter_complex",
          f"{graph}loudnorm=I={target}:TP=-1.5:LRA=11:linear=true:measured_I={m['input_i']}:"
          f"measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:"
          f"offset={m['target_offset']},aresample={SR}[a]",
          "-map", "[a]", "-t", f"{loop_s:.3f}", "-c:a", "aac", "-b:a", "160k", str(out)])
    return {"input_lufs": m["input_i"], "target_lufs": target}


# ---------------------------------------------------------------------- tool
class CatTvCompose(BaseTool):
    name = "cat_tv_compose"
    version = "0.1.0"
    tier = ToolTier.CORE
    capability = "video_post"
    provider = "ffmpeg"
    stability = ToolStability.EXPERIMENTAL
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.SEEDED

    dependencies = ["cmd:ffmpeg"]
    install_instructions = "Install FFmpeg: https://ffmpeg.org/download.html"
    agent_skills = ["ffmpeg"]
    capabilities = ["cat_tv_loop", "frame_rate_conversion", "seamless_audio_loop", "stream_copy_repeat"]
    best_for = ["long 'cat TV' videos: short AI clips of birds and squirrels looped for an hour, 1080p60"]
    not_good_for = ["videos with narration or on-screen text", "4K output"]

    input_schema = {
        "type": "object",
        "properties": {
            "clips": {"type": "array", "items": {"type": "object", "required": ["path"], "properties": {
                "path": {"type": "string"}}}, "description": "Approved clips (any size and rate); order is shuffled by seed"},
            "cuts": {"type": "array", "items": {"type": "object"},
                     "description": "Cut list from a plan_only call; rendered as given instead of planning from clips"},
            "sound_path": {"type": "string", "description": "Bird song / nature bed, licensed for reuse; looped and normalised"},
            "loop_seconds": {"type": "number", "default": 900, "minimum": SAMPLE_MIN_S, "maximum": LOOP_MAX_S,
                             "description": "10-20 min; as little as 30 s when sample is true"},
            "sample": {"type": "boolean", "default": False,
                       "description": "Idea-stage sample: loop_seconds may be 30-1200 and total_seconds is not rounded up"},
            "total_seconds": {"type": "number", "default": 3600, "minimum": 30, "maximum": TOTAL_MAX_S,
                              "description": "Final length; rounded to a whole number of loops"},
            "plan_only": {"type": "boolean", "default": False},
            "output_path": {"type": "string", "description": "Final video; the loop is saved next to it as loop.mp4"},
            "interpolation": {"type": "string", "enum": list(INTERPOLATION), "default": "blend",
                              "description": "How 24 fps clips reach 60 fps; mci is motion-compensated and 10x slower"},
            "loudness": {"type": "number", "default": -16, "description": "Integrated LUFS target (-16 ±2)"},
            "seed": {"type": "integer", "default": 1},
            "crf": {"type": "integer", "default": 20},
            "workers": {"type": "integer", "default": 3, "minimum": 1, "maximum": 8},
        },
    }

    resource_profile = ResourceProfile(cpu_cores=4, ram_mb=2048, vram_mb=0, disk_mb=6000, network_required=False)
    retry_policy = RetryPolicy(max_retries=1, retryable_errors=["FFmpeg error"])
    resume_support = ResumeSupport.FROM_START
    idempotency_key_fields = ["clips", "cuts", "sound_path", "loop_seconds", "total_seconds", "interpolation",
                              "loudness", "seed", "crf"]
    side_effects = ["writes the final video, loop.mp4 beside it, and <output>.cattv.json"]
    user_visible_verification = [
        "Open loop.mp4 and watch the seam where it ends and starts again: no click, no jump",
        "Contact sheet: every clip shows a bird or squirrel that moves; none is empty or deformed",
    ]

    @staticmethod
    def _sizes(inputs: dict[str, Any]) -> tuple[float, int, float]:
        loop_s = float(inputs.get("loop_seconds", 900))
        total_in = float(inputs.get("total_seconds", 3600))
        repeat = max(1, round(total_in / loop_s))
        return loop_s, repeat, loop_s * repeat

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        t0 = time.time()
        plan_only = bool(inputs.get("plan_only"))
        loop_s, repeat, total = self._sizes(inputs)
        lo = SAMPLE_MIN_S if inputs.get("sample") else LOOP_MIN_S
        if not lo <= loop_s <= LOOP_MAX_S:
            return ToolResult(success=False, error=f"loop_seconds must be {lo:.0f}-{LOOP_MAX_S:.0f}")
        if total > TOTAL_MAX_S + 1:
            return ToolResult(success=False, error=f"total length {total:.0f}s is over the {TOTAL_MAX_S:.0f}s limit")
        if not inputs.get("cuts") and not inputs.get("clips"):
            return ToolResult(success=False, error="Give clips (to plan) or cuts (to render a plan)")
        if not plan_only:
            if not inputs.get("output_path"):
                return ToolResult(success=False, error="output_path is required unless plan_only")
            if not inputs.get("sound_path"):
                return ToolResult(success=False, error="sound_path is required to render")
        sources = [c["path"] for c in inputs.get("clips") or []] + [c["source"] for c in inputs.get("cuts") or []]
        sound = inputs.get("sound_path")
        missing = sorted({str(p) for p in sources + ([sound] if sound else []) if not Path(p).is_file()})
        if missing:
            return ToolResult(success=False, error=f"Files not found: {', '.join(missing[:5])}")
        interp = inputs.get("interpolation", "blend")
        if interp not in INTERPOLATION:
            return ToolResult(success=False, error=f"interpolation must be one of {list(INTERPOLATION)}")

        try:
            cuts = inputs.get("cuts")
            if cuts:
                cuts = [{**c, "frames": round((c["out_seconds"] - c["in_seconds"]) * FPS)} for c in cuts]
                planned = sum(c["frames"] for c in cuts) / FPS
                if abs(planned - loop_s) > 0.2:
                    return ToolResult(success=False, error=(
                        f"cuts cover {planned:.2f}s but loop_seconds is {loop_s:.2f}s; plan again with plan_only"))
            else:
                clips = [{**c, "duration": probe_duration(Path(c["path"]))} for c in inputs["clips"]]
                cuts = plan_cuts(clips, loop_s, int(inputs.get("seed", 1)))
            plan = {"loop_seconds": round(loop_s, 3), "repeat": repeat, "total_duration_seconds": round(total, 3),
                    "cuts": cuts, "distinct_clips": len({c["source"] for c in cuts})}
            if plan_only:
                return ToolResult(success=True, data=plan, duration_seconds=round(time.time() - t0, 2))

            out = Path(inputs["output_path"])
            out.parent.mkdir(parents=True, exist_ok=True)
            loop_path = out.with_name("loop.mp4")
            vf_rate = INTERPOLATION[interp].format(fps=FPS)

            with tempfile.TemporaryDirectory(prefix="cat_tv_") as td:
                tmp = Path(td)

                def encode(job: tuple[int, dict[str, Any]]) -> Path:
                    i, c = job
                    seg = tmp / f"seg_{i:05d}.mp4"
                    # interpolate first (on the small picture), then scale: 3x cheaper than the other way round
                    g = (f"[0:v]{vf_rate},scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase:flags=lanczos"
                         f":out_color_matrix=bt709:out_range=tv,crop={OUT_W}:{OUT_H},setsar=1,{COLOR}[v]")
                    _run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-ss", f"{c['in_seconds']:.3f}",
                          "-i", str(c["source"]), "-filter_complex", g, "-map", "[v]", "-an",
                          "-frames:v", str(c["frames"]), "-c:v", "libx264", "-preset", "fast",
                          "-crf", str(inputs.get("crf", 20)), "-r", str(FPS), "-video_track_timescale", "15360",
                          str(seg)])
                    return seg

                with ThreadPoolExecutor(int(inputs.get("workers", 3))) as ex:
                    segs = list(ex.map(encode, enumerate(cuts)))
                lst = tmp / "segs.txt"
                lst.write_text("".join(f"file '{s.as_posix()}'\n" for s in segs), encoding="utf-8")
                audio = tmp / "bed.m4a"
                loud = build_loop_audio(Path(sound), audio, loop_s, float(inputs.get("loudness", -16)))
                _run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(lst),
                      "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c", "copy", "-movflags", "+faststart",
                      str(loop_path)])
                rep = tmp / "repeat.txt"
                rep.write_text(f"file '{loop_path.resolve().as_posix()}'\n" * repeat, encoding="utf-8")
                _run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-f", "concat", "-safe", "0", "-i", str(rep),
                      "-c", "copy", "-movflags", "+faststart", str(out)])
        except (RuntimeError, ValueError, OSError) as e:
            return ToolResult(success=False, error=str(e))

        report = {"output": str(out), "loop": str(loop_path), "resolution": f"{OUT_W}x{OUT_H}", "fps": FPS,
                  "duration_seconds": round(probe_duration(out), 3), "loop_duration_seconds": round(probe_duration(loop_path), 3),
                  "interpolation": interp, "sound": {"path": str(sound), **loud}, **plan}
        rp = Path(str(out) + ".cattv.json")
        rp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return ToolResult(success=True, data={**report, "report": str(rp)}, artifacts=[str(out), str(loop_path), str(rp)],
                          duration_seconds=round(time.time() - t0, 2))

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        loop_s = float(inputs.get("loop_seconds", 900))
        return loop_s * (0.25 if inputs.get("interpolation", "blend") == "blend" else 2.5)
