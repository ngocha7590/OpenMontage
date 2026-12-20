"""Video clip HTTP service (LTX-Video 2B distilled) for a machine with an NVIDIA GPU, used by the cat-tv pipeline.

GET  /health     -> {"status": "ok", "model", "loaded", "busy", "device"}
POST /generate   -> JSON {prompt, negative_prompt?, seed?, width?, height?, num_frames?, steps?}
                    reply: the MP4 file (video/mp4); header X-Seconds = generation time
                    429 {"detail": "OVERLOADED"} when another clip is being made (the caller retries later)

The GPU is shared with other services, so the model is loaded on the first request and dropped after
CATTV_IDLE_SECONDS without work.  One clip at a time.  A clip is about 20 s of work on an RTX 3060 (12 GB).
"""

from __future__ import annotations

import gc
import os
import tempfile
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

CHECKPOINT = os.environ.get("CATTV_CHECKPOINT", "/models/cache/cattv/ltxv-2b-0.9.8-distilled.safetensors")
T5_DIR = os.environ.get("CATTV_T5_DIR", str(Path.home() / "cattv-bench" / "t5"))
IDLE = float(os.environ.get("CATTV_IDLE_SECONDS", "600"))
FPS = 24

_busy = threading.Lock()
_state: dict = {"pipe": None, "last": 0.0}


class Job(BaseModel):
    prompt: str = Field(min_length=10, max_length=1500)
    negative_prompt: str = "worst quality, blurry, deformed, distorted, extra limbs, text, watermark"
    seed: int = 0
    width: int = Field(832, ge=256, le=1280)
    height: int = Field(480, ge=256, le=768)
    num_frames: int = Field(121, ge=9, le=161)       # 8k+1; 121 = 5 s at 24 fps
    steps: int = Field(8, ge=4, le=30)


def _load() -> None:
    import torch
    from diffusers import AutoencoderKLLTXVideo, FlowMatchEulerDiscreteScheduler, LTXPipeline, LTXVideoTransformer3DModel
    from transformers import AutoTokenizer, T5EncoderModel

    tr = LTXVideoTransformer3DModel.from_single_file(CHECKPOINT, torch_dtype=torch.bfloat16)
    vae = AutoencoderKLLTXVideo.from_single_file(CHECKPOINT, torch_dtype=torch.bfloat16)
    te = T5EncoderModel.from_pretrained(T5_DIR, torch_dtype=torch.bfloat16)
    pipe = LTXPipeline(transformer=tr, vae=vae, text_encoder=te, tokenizer=AutoTokenizer.from_pretrained(T5_DIR),
                       scheduler=FlowMatchEulerDiscreteScheduler())
    pipe.enable_model_cpu_offload()
    pipe.vae.enable_tiling()
    _state["pipe"] = pipe


def _unload() -> None:
    _state["pipe"] = None
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass


def _generate(job: Job) -> tuple[str, float]:
    import torch
    from diffusers.utils import export_to_video

    if _state["pipe"] is None:
        _load()
    t = time.time()
    frames = _state["pipe"](prompt=job.prompt, negative_prompt=job.negative_prompt, width=job.width,
                            height=job.height, num_frames=job.num_frames, num_inference_steps=job.steps,
                            guidance_scale=1.0, generator=torch.Generator("cuda").manual_seed(job.seed)).frames[0]
    fd, path = tempfile.mkstemp(suffix=".mp4", prefix="cattv_")
    os.close(fd)
    export_to_video(frames, path, fps=FPS)
    _state["last"] = time.time()
    return path, time.time() - t


def _reaper() -> None:
    while True:
        time.sleep(30)
        if _state["pipe"] is not None and time.time() - _state["last"] > IDLE and _busy.acquire(blocking=False):
            try:
                _unload()
            finally:
                _busy.release()


app = FastAPI(title="cattv-clip-server")
threading.Thread(target=_reaper, daemon=True).start()


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "model": Path(CHECKPOINT).name, "loaded": _state["pipe"] is not None,
            "busy": _busy.locked(), "device": "cuda"}


@app.post("/generate")
async def generate(job: Job):
    if not _busy.acquire(blocking=False):
        raise HTTPException(429, "OVERLOADED")
    try:
        path, secs = await run_in_threadpool(_generate, job)
    except Exception as e:                                 # CUDA OOM when another service holds the GPU, etc.
        _busy.release()
        _unload()
        raise HTTPException(500, f"{type(e).__name__}: {str(e)[:300]}")
    return FileResponse(path, media_type="video/mp4", headers={"X-Seconds": f"{secs:.1f}"},
                        background=BackgroundTask(lambda: (os.unlink(path), _busy.release())))
