#!/bin/sh
set -e
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$XDG_RUNTIME_DIR/bus}"
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -d "$XDG_RUNTIME_DIR" ]; then
    for f in "$XDG_RUNTIME_DIR"/wayland-*; do
        if [ -S "$f" ]; then
            export WAYLAND_DISPLAY="$(basename "$f")"
            break
        fi
    done
fi
export DISPLAY="${DISPLAY:-:0}"
export PYTHONUNBUFFERED=1
cd "$SCRIPT_DIR"
PY="$SCRIPT_DIR/venv/bin/python"
if [ ! -x "$PY" ]; then
    PY="python3"
fi
exec "$PY" "$SCRIPT_DIR/voice_input.py" --daemon
