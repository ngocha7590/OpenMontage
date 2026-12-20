"""Cat TV clip generator: asks the clip server on the GPU machine (``scripts/cattv-server``) for short AI clips.

``CATTV_GEN_URL`` points at the server, e.g. ``http://10.1.10.126:3206``.  Clips come back as 832x480, 24 fps MP4
files of about 5 s, one every ~20 s on an RTX 3060.  Each file is saved with a sidecar ``<clip>.json`` (prompt, seed,
model, seconds) so the asset stage can record where every clip came from.

Prompt rules measured in RS-2 (orchestra/PLAN-05.md): name the species and its look, one concrete action, keep the
animal large in frame, and finish with the camera line.  ``build_prompt`` adds that line.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import requests

from tools.base_tool import (
    BaseTool,
    Determinism,
    ExecutionMode,
    ResourceProfile,
    ResumeSupport,
    RetryPolicy,
    ToolResult,
    ToolRuntime,
    ToolStability,
    ToolStatus,
    ToolTier,
)

CAMERA = ("static locked-off camera, natural daylight, shallow depth of field, sharp detail, "
          "shot on telephoto lens, nature documentary")
MODEL = "LTX-Video 2B 0.9.8 distilled"


def build_prompt(subject: str) -> str:
    """Subject with its action, plus the camera line that gave clean clips in RS-2."""
    s = subject.strip().rstrip(".,")
    return f"{s}, {CAMERA}"


class CatTvClipgen(BaseTool):
    name = "cat_tv_clipgen"
    version = "0.1.0"
    tier = ToolTier.GENERATE
    capability = "video_generation"
    provider = "cattv_server"
    stability = ToolStability.EXPERIMENTAL
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.SEEDED
    runtime = ToolRuntime.API

    install_instructions = ("Run scripts/cattv-server/install.sh on the GPU machine, then set "
                            "CATTV_GEN_URL=http://<machine>:3206")
    agent_skills = []
    capabilities = ["text_to_video"]
    supports = {"reference_image": False, "offline": True, "native_audio": False}
    best_for = ["many short, calm clips of birds and squirrels for cat-tv, generated on a local GPU"]
    not_good_for = ["small or distant animals (they come out as specks)", "people", "text on screen"]

    input_schema = {
        "type": "object",
        "required": ["shots", "output_dir"],
        "properties": {
            "shots": {"type": "array", "minItems": 1, "items": {"type": "object", "required": ["id", "subject"],
                      "properties": {"id": {"type": "string", "pattern": "^[A-Za-z0-9_-]+$"},
                                     "subject": {"type": "string",
                                                 "description": "Species, look, one action, e.g. 'An eastern gray squirrel runs along a fence rail and sits up to nibble a nut'"},
                                     "seed": {"type": "integer", "default": 0}}}},
            "output_dir": {"type": "string"},
            "width": {"type": "integer", "default": 832, "description": "Multiple of 32"},
            "height": {"type": "integer", "default": 480, "description": "Multiple of 32"},
            "num_frames": {"type": "integer", "default": 121, "description": "8k+1; 121 = 5 s"},
            "steps": {"type": "integer", "default": 8},
            "skip_existing": {"type": "boolean", "default": True},
            "max_wait_seconds": {"type": "number", "default": 1800, "description": "Total time given to the batch"},
        },
    }

    resource_profile = ResourceProfile(cpu_cores=1, ram_mb=256, vram_mb=0, disk_mb=500, network_required=True)
    retry_policy = RetryPolicy(max_retries=1, retryable_errors=["OVERLOADED"])
    resume_support = ResumeSupport.FROM_START
    idempotency_key_fields = ["shots", "width", "height", "num_frames", "steps"]
    side_effects = ["writes <id>.mp4 and <id>.json per shot into output_dir"]

    @staticmethod
    def _url() -> str:
        return os.environ.get("CATTV_GEN_URL", "").strip().rstrip("/")

    def get_status(self) -> ToolStatus:
        url = self._url()
        if not url:
            return ToolStatus.UNAVAILABLE
        try:
            return ToolStatus.AVAILABLE if requests.get(f"{url}/health", timeout=4).ok else ToolStatus.UNAVAILABLE
        except requests.RequestException:
            return ToolStatus.UNAVAILABLE

    def estimate_cost(self, inputs: dict[str, Any]) -> float:
        return 0.0

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        return 22.0 * len(inputs.get("shots", [])) * (inputs.get("num_frames", 121) / 121)

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        url = self._url()
        if not url:
            return ToolResult(success=False, error="CATTV_GEN_URL is not set. " + self.install_instructions)
        out_dir = Path(inputs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + float(inputs.get("max_wait_seconds", 1800))
        made, skipped, failed = [], [], []
        t0 = time.time()
        for shot in inputs["shots"]:
            clip = out_dir / f"{shot['id']}.mp4"
            if inputs.get("skip_existing", True) and clip.is_file() and clip.with_suffix(".json").is_file():
                skipped.append(str(clip))
                continue
            body = {"prompt": build_prompt(shot["subject"]), "seed": int(shot.get("seed", 0)),
                    "width": int(inputs.get("width", 832)), "height": int(inputs.get("height", 480)),
                    "num_frames": int(inputs.get("num_frames", 121)), "steps": int(inputs.get("steps", 8))}
            while True:                                    # the server makes one clip at a time; 429 = wait and ask again
                if time.time() > deadline:
                    failed.append({"id": shot["id"], "error": "max_wait_seconds reached"})
                    break
                try:
                    r = requests.post(f"{url}/generate", json=body, timeout=600)
                except requests.RequestException as e:
                    failed.append({"id": shot["id"], "error": f"server unreachable: {e}"[:200]})
                    break
                if r.status_code == 429:
                    time.sleep(10)
                    continue
                if not r.ok:
                    failed.append({"id": shot["id"], "error": f"HTTP {r.status_code}: {r.text[:200]}"})
                    break
                clip.write_bytes(r.content)
                clip.with_suffix(".json").write_text(json.dumps({
                    "id": shot["id"], "prompt": body["prompt"], "seed": body["seed"], "model": MODEL,
                    "size": f"{body['width']}x{body['height']}", "num_frames": body["num_frames"],
                    "steps": body["steps"], "seconds": float(r.headers.get("X-Seconds", 0)),
                    "license": "generated (model terms apply)", "generator": "cat_tv_clipgen"}, indent=2), encoding="utf-8")
                made.append(str(clip))
                break
            if failed and failed[-1]["id"] == shot["id"] and failed[-1]["error"].startswith(("server unreachable", "max_wait")):
                break                                      # no point asking again if the server is gone
        data = {"made": made, "skipped_existing": skipped, "failed": failed, "model": MODEL}
        return ToolResult(success=bool(made or skipped) and not (failed and not made and not skipped), data=data,
                          error=None if not failed else f"{len(failed)} shot(s) failed", artifacts=made,
                          duration_seconds=round(time.time() - t0, 2))
