#!/usr/bin/env bash
# Start the StemStudio AI Gradio Web UI for GitHub Codespaces.
#
# Finds the Python environment that has both gradio and audio-separator
# (the TUI virtual environment created by scripts/install.sh is preferred),
# avoids duplicate servers, then launches the Web UI on port 7860 and waits
# up to 30 seconds for http://127.0.0.1:7860 to respond.

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_FILE="/tmp/stemstudio_web.log"
HOST="0.0.0.0"
PORT="7860"
URL="http://127.0.0.1:${PORT}"

if command -v pgrep >/dev/null 2>&1 && pgrep -f "colab/colab_app.py" >/dev/null 2>&1; then
    echo "[stemstudio] Web UI is already running on port ${PORT} (pid $(pgrep -f "colab/colab_app.py" | tr '\n' ' '))."
    exit 0
fi

find_python() {
    local candidate
    for candidate in \
        "${STEMSTUDIO_WEB_PYTHON:-}" \
        "$HOME/.local/share/StemStudioAI/tui-venv/bin/python" \
        "$REPO_DIR/.venv/bin/python" \
        "$REPO_DIR/venv/bin/python" \
        "$(command -v python3 2>/dev/null || true)" \
        "$(command -v python 2>/dev/null || true)"
    do
        [ -n "$candidate" ] || continue
        [ -x "$candidate" ] || continue
        if "$candidate" -c "import gradio, audio_separator" >/dev/null 2>&1; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

PYTHON_BIN="$(find_python || true)"
if [ -z "$PYTHON_BIN" ]; then
    echo "[stemstudio] ERROR: No Python with both gradio and audio-separator was found."
    echo "[stemstudio] Checked: ~/.local/share/StemStudioAI/tui-venv/bin/python, $REPO_DIR/.venv/bin/python, python3."
    echo "[stemstudio] Re-run the Codespaces setup (scripts/install.sh + pip install gradio \"audioread==3.1.0\")."
    exit 1
fi

cd "$REPO_DIR" || exit 1

echo "[stemstudio] Starting StemStudio AI Web UI with $PYTHON_BIN ..."
: > "$LOG_FILE"
nohup "$PYTHON_BIN" -u colab/colab_app.py --host "$HOST" --port "$PORT" --no-share > "$LOG_FILE" 2>&1 &
WEB_PID=$!

for _ in $(seq 1 30); do
    if ! kill -0 "$WEB_PID" 2>/dev/null; then
        echo "[stemstudio] ERROR: Web UI process exited before it became ready."
        echo "[stemstudio] --- $LOG_FILE ---"
        tail -n 40 "$LOG_FILE" 2>/dev/null || true
        exit 1
    fi
    if curl -fsS --max-time 2 "$URL/" >/dev/null 2>&1; then
        echo "[stemstudio] StemStudio AI Web UI is ready: $URL (port ${PORT}, pid ${WEB_PID})."
        echo "[stemstudio] Log: $LOG_FILE"
        exit 0
    fi
    sleep 1
done

echo "[stemstudio] ERROR: Web UI did not respond at $URL within 30 seconds."
echo "[stemstudio] --- tail $LOG_FILE ---"
tail -n 40 "$LOG_FILE" 2>/dev/null || true
exit 1
