"""transcriber with LOCAL_STT_URL: server first, local engine or a clear error when it does not answer."""

import json
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tools.analysis.transcriber import Transcriber
from tools.base_tool import ToolStatus

SEG = {"id": 1, "start": 0.0, "end": 0.4, "text": "xin chào",
       "words": [{"word": " xin", "start": 0.0, "end": 0.2, "probability": 0.9},
                 {"word": " chào", "start": 0.2, "end": 0.4, "probability": 0.9}]}


@pytest.fixture
def server(monkeypatch):
    seen = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, d):
            b = json.dumps(d).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._json({"status": "ok"})

        def do_POST(self):
            seen.update(path=self.path, body=self.rfile.read(int(self.headers["Content-Length"])))
            self._json({"language": "vi", "duration": 0.5, "model": "large-v3-turbo", "device": "cuda",
                        "segments": [SEG]})

    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setenv("LOCAL_STT_URL", f"http://127.0.0.1:{s.server_port}/")
    yield seen
    s.shutdown()


@pytest.fixture
def wav(tmp_path):
    p = tmp_path / "a.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=0.5", str(p)], check=True)
    return p


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_server_is_used_without_a_local_engine(server, wav, monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    t = Transcriber()
    assert t.get_status() == ToolStatus.AVAILABLE
    r = t.execute({"input_path": str(wav), "language": "vi"})
    assert r.success, r.error
    assert [w["word"] for w in r.data["word_timestamps"]] == [" xin", " chào"]
    assert r.data["device"] == "cuda" and r.data["model_size"] == "large-v3-turbo"
    assert server["path"] == "/v1/transcribe?language=vi" and server["body"][:4] == b"fLaC"
    assert (wav.parent / "a_transcript.json").is_file()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_dead_server_is_named_in_the_error(wav, monkeypatch):
    monkeypatch.setenv("LOCAL_STT_URL", "http://127.0.0.1:9")
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    assert Transcriber().get_status() == ToolStatus.UNAVAILABLE
    r = Transcriber().execute({"input_path": str(wav)})
    assert not r.success and "127.0.0.1:9" in r.error and "pip install faster-whisper" in r.error
