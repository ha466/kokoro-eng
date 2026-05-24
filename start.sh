#!/usr/bin/env bash
# ============================================================
#  start.sh — launch the Kokoro TTS server in the background
# ============================================================
set -euo pipefail

PORT="${PORT:-8880}"
HOST="${HOST:-0.0.0.0}"
LOG_FILE="${LOG_FILE:-kokoro-tts.log}"
PID_FILE="kokoro-tts.pid"

# ── Check Python ──────────────────────────────────────────────
python3 -c "import kokoro" 2>/dev/null || {
    echo "[!] kokoro not found. Installing dependencies …"
    pip install -r requirements.txt
}

# ── Kill old instance if running ──────────────────────────────
if [[ -f "$PID_FILE" ]]; then
    OLD_PID=$(cat "$PID_FILE")
    if kill -0 "$OLD_PID" 2>/dev/null; then
        echo "[*] Stopping old server (PID $OLD_PID) …"
        kill "$OLD_PID"
        sleep 1
    fi
    rm -f "$PID_FILE"
fi

# ── Launch ────────────────────────────────────────────────────
echo "[*] Starting Kokoro TTS server on $HOST:$PORT …"
nohup python3 -m uvicorn server:app \
    --host "$HOST" \
    --port "$PORT" \
    --workers 1 \
    --log-level info \
    >> "$LOG_FILE" 2>&1 &

echo $! > "$PID_FILE"
echo "[✓] Server started! PID=$(cat $PID_FILE)"
echo "[✓] Docs:  http://localhost:$PORT/docs"
echo "[✓] Logs:  tail -f $LOG_FILE"
