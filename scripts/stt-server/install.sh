#!/usr/bin/env bash
# Install or update the speech-to-text service for the current user on Ubuntu + NVIDIA. No sudo needed.
#   bash install.sh [port]          (default 3205)
set -euo pipefail
PORT="${1:-3205}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$HOME/whisper-stt"
MODELS="${STT_MODEL_DIR:-$([ -w /models/cache ] && echo /models/cache/whisper || echo "$ROOT/models")}"
PY="${PYTHON:-}"
for c in python3.11 python3.12 python3.13 "$HOME/f5tts/.venv/bin/python"; do
  [ -n "$PY" ] || { command -v "$c" >/dev/null 2>&1 && PY="$(readlink -f "$(command -v "$c")")"; }
done
[ -n "$PY" ] || { echo "Python 3.11-3.13 not found; set PYTHON=/path/to/python"; exit 1; }

mkdir -p "$ROOT/service" "$MODELS" "$HOME/.config/systemd/user"
cp "$HERE/app.py" "$ROOT/service/app.py"
[ -x "$ROOT/.venv/bin/python" ] || "$PY" -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install -q --upgrade pip
"$ROOT/.venv/bin/python" -m pip install -q faster-whisper fastapi uvicorn nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
SITE="$("$ROOT/.venv/bin/python" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"

cat > "$HOME/.config/systemd/user/whisper-stt.service" <<UNIT
[Unit]
Description=faster-whisper speech-to-text HTTP service
After=network.target
[Service]
WorkingDirectory=$ROOT/service
Environment=LD_LIBRARY_PATH=$SITE/nvidia/cublas/lib:$SITE/nvidia/cudnn/lib
Environment=STT_MODEL=large-v3-turbo
Environment=STT_MODEL_DIR=$MODELS
Environment=STT_IDLE_SECONDS=300
ExecStart=$ROOT/.venv/bin/uvicorn app:app --host 0.0.0.0 --port $PORT --log-level info
Restart=on-failure
RestartSec=5
[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable whisper-stt.service
systemctl --user restart whisper-stt.service
for _ in $(seq 20); do curl -fs "http://127.0.0.1:$PORT/health" && { echo; exit 0; }; sleep 1; done
systemctl --user status whisper-stt.service --no-pager | tail -20
exit 1
