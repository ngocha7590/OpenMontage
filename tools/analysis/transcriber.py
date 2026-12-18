"""Transcription tool wrapping faster-whisper / WhisperX.

Provides speech-to-text with word-level timestamps and optional speaker
diarization. Falls back gracefully when GPU or diarization dependencies
are not available.

When ``LOCAL_STT_URL`` points to a speech-to-text server (``scripts/stt-server``), that server is used first, so a
laptop can borrow another machine's GPU. If it does not answer, a local faster-whisper is used when installed.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from tools.base_tool import (
    BaseTool,
    Determinism,
    ExecutionMode,
    ResourceProfile,
    RetryPolicy,
    ResumeSupport,
    ToolResult,
    ToolStability,
    ToolStatus,
    ToolTier,
)


class Transcriber(BaseTool):
    name = "transcriber"
    version = "0.1.0"
    tier = ToolTier.CORE
    capability = "analysis"
    provider = "whisperx"
    stability = ToolStability.EXPERIMENTAL
    execution_mode = ExecutionMode.SYNC
    determinism = Determinism.DETERMINISTIC

    dependencies = ["python:faster_whisper"]
    install_instructions = (
        "pip install faster-whisper  # CPU mode\n"
        "pip install faster-whisper[gpu]  # GPU mode (requires CUDA)\n"
        "pip install whisperx  # For diarization support\n"
        "or set LOCAL_STT_URL to a server started from scripts/stt-server (its own GPU machine)"
    )
    agent_skills = ["speech-to-text"]

    capabilities = [
        "transcribe",
        "word_timestamps",
        "diarization",
        "language_detection",
    ]

    input_schema = {
        "type": "object",
        "required": ["input_path"],
        "properties": {
            "input_path": {"type": "string", "description": "Path to audio or video file"},
            "model_size": {
                "type": "string",
                "enum": ["tiny", "base", "small", "medium", "large-v2", "large-v3"],
                "default": "base",
                "description": "Local runs only; a LOCAL_STT_URL server uses the model it was started with",
            },
            "language": {"type": "string", "description": "ISO 639-1 language code, or null for auto-detect"},
            "diarize": {"type": "boolean", "default": False},
            "output_dir": {"type": "string", "description": "Directory for output files"},
        },
    }

    output_schema = {
        "type": "object",
        "properties": {
            "segments": {"type": "array"},
            "word_timestamps": {"type": "array"},
            "language": {"type": "string"},
            "duration_seconds": {"type": "number"},
        },
    }

    resource_profile = ResourceProfile(
        cpu_cores=2,
        ram_mb=2048,
        vram_mb=0,  # CPU by default; GPU optional
        disk_mb=500,
        network_required=False,
    )

    retry_policy = RetryPolicy(max_retries=1, retryable_errors=["MemoryError"])
    resume_support = ResumeSupport.FROM_START
    idempotency_key_fields = ["input_path", "model_size", "language"]
    side_effects = ["writes transcript JSON to output_dir"]
    fallback = None
    user_visible_verification = [
        "Check transcript text against source audio",
        "Verify word timestamps align with speech",
    ]

    @staticmethod
    def server_url() -> str:
        return os.environ.get("LOCAL_STT_URL", "").strip().rstrip("/")

    def server_health(self, timeout: float = 3.0) -> dict[str, Any] | None:
        """The server's /health reply, or None when it is not configured or does not answer."""
        url = self.server_url()
        if not url:
            return None
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=timeout) as resp:
                info = json.loads(resp.read())
            return info if info.get("status") == "ok" else None
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def _transcribe_remote(self, path: Path, language: str | None) -> dict[str, Any]:
        """Send 16 kHz mono FLAC (small, lossless) instead of the original file, which may be a large video."""
        with tempfile.TemporaryDirectory(prefix="stt_") as td:
            flac = Path(td) / "audio.flac"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", str(path), "-vn", "-ac", "1",
                            "-ar", "16000", str(flac)], check=True, capture_output=True)
            query = f"?{urllib.parse.urlencode({'language': language})}" if language else ""
            req = urllib.request.Request(f"{self.server_url()}/v1/transcribe{query}", data=flac.read_bytes(),
                                         headers={"Content-Type": "audio/flac"}, method="POST")
            with urllib.request.urlopen(req, timeout=1800) as resp:
                return json.loads(resp.read())

    def get_status(self) -> ToolStatus:
        if self.server_health():
            return ToolStatus.AVAILABLE
        try:
            import faster_whisper  # noqa: F401
            return ToolStatus.AVAILABLE
        except ImportError:
            return ToolStatus.UNAVAILABLE

    def _has_diarization(self) -> bool:
        try:
            import whisperx  # noqa: F401
            return True
        except ImportError:
            return False

    def estimate_runtime(self, inputs: dict[str, Any]) -> float:
        """Rough estimate: ~0.5x real-time on CPU for 'base' model."""
        return 60.0  # conservative default

    def execute(self, inputs: dict[str, Any]) -> ToolResult:
        input_path = Path(inputs["input_path"])
        model_size = inputs.get("model_size", "base")
        language = inputs.get("language")
        diarize = inputs.get("diarize", False)
        output_dir = Path(inputs.get("output_dir", input_path.parent))

        if not input_path.exists():
            return ToolResult(success=False, error=f"Input file not found: {input_path}")

        output_dir.mkdir(parents=True, exist_ok=True)
        start = time.time()

        server_error = None
        if self.server_url():
            try:
                if not self.server_health():
                    raise OSError("no answer from /health")
                res = self._transcribe_remote(input_path, language)
                return self._finish(input_path, output_dir, start, {
                    "segments": res["segments"],
                    "word_timestamps": [w for s in res["segments"] for w in s.get("words", [])],
                    "language": language or res["language"],
                    "duration_seconds": res["duration"],
                    "model_size": res["model"],
                    "device": res["device"],
                    "server": self.server_url(),
                    "gpu_fallback_reason": res.get("gpu_fallback_reason"),
                }, diarize)
            except (urllib.error.URLError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
                server_error = f"{self.server_url()}: {exc}"

        try:
            from faster_whisper import WhisperModel
        except ImportError:
            hint = "faster-whisper is not installed. Run: pip install faster-whisper"
            return ToolResult(
                success=False,
                error=f"LOCAL_STT_URL server failed ({server_error}) and {hint}" if server_error else hint,
            )

        # faster-whisper executes through CTranslate2, so that runtime—not
        # PyTorch—is authoritative for CUDA availability and compute types.
        device = "cpu"
        compute_type = "int8"
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                supported = ctranslate2.get_supported_compute_types("cuda")
                for candidate in ("float16", "int8_float16", "float32"):
                    if candidate in supported:
                        device = "cuda"
                        compute_type = candidate
                        break
        except Exception:
            # Probing is advisory. CPU remains a safe deterministic baseline.
            pass

        def _transcribe_on(selected_device: str, selected_compute_type: str):
            model = WhisperModel(
                model_size,
                device=selected_device,
                compute_type=selected_compute_type,
            )
            segments_iter, transcription_info = model.transcribe(
                str(input_path),
                language=language,
                word_timestamps=True,
                vad_filter=True,
            )

            parsed_segments = []
            parsed_words = []
            # faster-whisper evaluates lazily. Draining the iterator here keeps
            # missing CUDA runtime libraries inside the fallback boundary.
            for seg in segments_iter:
                seg_data = {
                    "id": seg.id,
                    "start": round(seg.start, 3),
                    "end": round(seg.end, 3),
                    "text": seg.text.strip(),
                }

                if seg.words:
                    words = []
                    for word in seg.words:
                        word_entry = {
                            "word": word.word,
                            "start": round(word.start, 3),
                            "end": round(word.end, 3),
                            "probability": round(word.probability, 3),
                        }
                        words.append(word_entry)
                        parsed_words.append(word_entry)
                    seg_data["words"] = words

                parsed_segments.append(seg_data)

            return parsed_segments, parsed_words, transcription_info

        gpu_fallback_reason = None
        try:
            segments, word_timestamps, info = _transcribe_on(device, compute_type)
        except Exception as exc:
            if device == "cpu":
                raise
            gpu_fallback_reason = f"{type(exc).__name__}: {exc}"
            device = "cpu"
            compute_type = "int8"
            segments, word_timestamps, info = _transcribe_on(device, compute_type)

        return self._finish(input_path, output_dir, start, {
            "segments": segments,
            "word_timestamps": word_timestamps,
            "language": language or info.language,
            "duration_seconds": round(info.duration, 3),
            "model_size": model_size,
            "device": device,
            "compute_type": compute_type,
            "gpu_fallback_reason": gpu_fallback_reason,
            **({"server_error": server_error} if server_error else {}),
        }, diarize)

    def _finish(
        self, input_path: Path, output_dir: Path, start: float, result_data: dict[str, Any], diarize: bool
    ) -> ToolResult:
        # Optional diarization pass
        if diarize and self._has_diarization():
            result_data["segments"] = self._apply_diarization(
                str(input_path), result_data["segments"], result_data["language"]
            )

        # Write transcript JSON
        output_path = output_dir / f"{input_path.stem}_transcript.json"
        output_path.write_text(json.dumps(result_data, indent=2), encoding="utf-8")

        return ToolResult(
            success=True,
            data=result_data,
            artifacts=[str(output_path)],
            duration_seconds=round(time.time() - start, 2),
        )

    def _apply_diarization(
        self,
        audio_path: str,
        segments: list[dict],
        language: str,
    ) -> list[dict]:
        """Apply WhisperX diarization to assign speaker labels."""
        try:
            import whisperx

            # Load audio for alignment
            audio = whisperx.load_audio(audio_path)

            # Align segments with word timestamps
            align_model, align_metadata = whisperx.load_align_model(
                language_code=language, device="cpu"
            )
            aligned = whisperx.align(
                segments, align_model, align_metadata, audio, device="cpu"
            )

            # Diarize
            import os
            hf_token = os.environ.get("HF_TOKEN")
            if not hf_token:
                # Can't diarize without HuggingFace token for pyannote
                return segments

            diarize_model = whisperx.DiarizationPipeline(
                use_auth_token=hf_token, device="cpu"
            )
            diarize_segments = diarize_model(audio)
            result = whisperx.assign_word_speakers(diarize_segments, aligned)

            return result.get("segments", segments)
        except Exception:
            # Diarization is best-effort; return original segments on failure
            return segments
