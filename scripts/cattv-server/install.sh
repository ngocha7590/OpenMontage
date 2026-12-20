#!/usr/bin/env bash
# Install or update the clip service for the current user on Ubuntu + NVIDIA. No sudo needed.
#   bash install.sh [port]          (default 3206)
# Needs the model files already in place: the LTX checkpoint and the T5-XXL bf16 text encoder
# (see orchestra/PLAN-05.md, section 3.3). Weights are about 15 GB; check `df -h / /models` first.
set -euo pipefail
PORT="${1:-3206}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$HOME/cattv-bench"
CHECKPOINT="${CATTV_CHECKPOINT:-/models/cache/cattv/ltxv-2b-0.9.8-distilled.safetensors}"
T5="${CATTV_T5_DIR:-$ROOT/t5}"
export PATH="$HOME/.local/bin:$PATH"
[ -f "$CHECKPOINT" ] || { echo "missing $CHECKPOINT"; exit 1; }
[ -d "$T5" ] || { echo "missing $T5"; exit 1; }

mkdir -p "$ROOT/service" "$HOME/.config/systemd/user"
cp "$HERE/app.py" "$ROOT/service/app.py"
if [ ! -x "$ROOT/bin/python" ]; then
  command -v uv >/dev/null || { echo "install uv first: curl -LsSf https://astral.sh/uv/install.sh | sh"; exit 1; }
  uv venv "$ROOT" -q
  uv pip install -q --python "$ROOT/bin/python" torch diffusers transformers accelerate sentencepiece protobuf imageio imageio-ffmpeg
fi
uv pip install -q --python "$ROOT/bin/python" fastapi uvicorn pydantic

cat > "$HOME/.config/systemd/user/cattv-clips.service" <<UNIT
[Unit]
Description=cat-tv video clip HTTP service (LTX-Video 2B)
After=network.target
[Service]
WorkingDirectory=$ROOT/service
Environment=CATTV_CHECKPOINT=$CHECKPOINT
Environment=CATTV_T5_DIR=$T5
Environment=CATTV_IDLE_SECONDS=600
Environment=HF_HUB_DISABLE_XET=1
ExecStart=$ROOT/bin/uvicorn app:app --host 0.0.0.0 --port $PORT --log-level info
Restart=on-failure
RestartSec=5
[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable cattv-clips.service
systemctl --user restart cattv-clips.service
for _ in $(seq 20); do curl -fs "http://127.0.0.1:$PORT/health" && { echo; exit 0; }; sleep 1; done
systemctl --user status cattv-clips.service --no-pager | tail -20
exit 1
