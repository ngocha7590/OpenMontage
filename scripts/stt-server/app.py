"""Speech-to-text HTTP service (faster-whisper) for a machine with an NVIDIA GPU.

GET  /health         -> {"status": "ok", "model", "loaded", "device"}
POST /v1/transcribe  -> body: any audio file ffmpeg can read; query: language (optional), vad (default true)
                        {"language", "duration", "model", "device", "segments": [{start, end, text, words: [...]}]}

The GPU is shared, so the model is loaded on the first request and dropped after STT_IDLE_SECONDS without work.
When the GPU has no room the request runs on the CPU; the reply says which device was used.
"""

from __future__ import annotations

import gc
import os
import tempfile
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

MODEL = os.environ.get("STT_MODEL", "large-v3-turbo")
MODEL_DIR = os.environ.get("STT_MODEL_DIR") or None
IDLE = float(os.environ.get("STT_IDLE_SECONDS", "300"))
MAX_MB = float(os.environ.get("STT_MAX_MB", "500"))

_lock = threading.Lock()            # one transcription at a time; others wait
_state: dict = {"model": None, "device": None, "last": 0.0}


def _load(device: str) -> None:
    from faster_whisper import WhisperModel
    _state["model"] = WhisperModel(MODEL, device=device, download_root=MODEL_DIR,
                                   compute_type="int8_float16" if device == "cuda" else "int8")
    _state["device"] = device


def _unload() -> None:
    _state.update(model=None, device=None)
    gc.collect()


def _run(path: str, language: str | None, vad: bool) -> dict:
    segs, info = _state["model"].transcribe(path, language=language, word_timestamps=True, vad_filter=vad,
                                            condition_on_previous_text=False)
    out = [{"id": s.id, "start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip(),
            "words": [{"word": w.word, "start": round(w.start, 3), "end": round(w.end, 3),
                       "probability": round(w.probability, 3)} for w in s.words or []]} for s in segs]
    return {"language": info.language, "duration": round(info.duration, 3), "segments": out}


def _transcribe(path: str, language: str | None, vad: bool) -> dict:
    with _lock:
        try:
            note = None
            try:
                if _state["model"] is None:
                    _load("cuda")
                res = _run(path, language, vad)
            except RuntimeError as e:                       # CUDA out of memory / CUDA libraries missing
                if _state["device"] == "cpu" or not any(k in str(e).lower() for k in ("cuda", "memory", "cublas", "cudnn")):
                    raise
                note = str(e)[:200]
                _unload()
                _load("cpu")
                res = _run(path, language, vad)
            res.update(model=MODEL, device=_state["device"], gpu_fallback_reason=note)
            if _state["device"] == "cpu":
                _unload()                                   # try the GPU again next time
            return res
        finally:
            _state["last"] = time.monotonic()


def _reaper() -> None:
    while True:
        time.sleep(20)
        if _state["model"] is not None and time.monotonic() - _state["last"] > IDLE and _lock.acquire(blocking=False):
            try:
                _unload()
            finally:
                _lock.release()


@asynccontextmanager
async def _life(_: FastAPI):
    threading.Thread(target=_reaper, daemon=True).start()
    yield


app = FastAPI(title="whisper-stt", lifespan=_life)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "backend": "faster-whisper", "model": MODEL, "loaded": _state["model"] is not None,
            "device": _state["device"]}


@app.post("/v1/transcribe")
async def transcribe(request: Request, language: str | None = Query(None, pattern="^[a-z]{2,3}$"),
                     vad: bool = True) -> dict:
    with tempfile.NamedTemporaryFile(suffix=".audio") as f:
        n = 0
        async for chunk in request.stream():
            n += len(chunk)
            if n > MAX_MB * 1e6:
                raise HTTPException(413, f"audio is larger than {MAX_MB:.0f} MB")
            f.write(chunk)
        if not n:
            raise HTTPException(400, "empty body")
        f.flush()
        try:
            return await run_in_threadpool(_transcribe, f.name, language, vad)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(422, f"{type(e).__name__}: {e}"[:400]) from e
