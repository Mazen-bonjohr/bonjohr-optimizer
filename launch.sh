#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp}/bonjohr-optimizer"
mkdir -p "$RUNTIME_DIR"
INFO_FILE="$RUNTIME_DIR/server.info"
PID_FILE="$RUNTIME_DIR/server.pid"

if [[ "${1:-}" == "--boost" || "${1:-}" == "--trim-ram" ]]; then
  exec python3 "$APP_DIR/app.py" "$1"
fi

FORCE_RESTART=0
if [[ "${1:-}" == "--restart" ]]; then
  FORCE_RESTART=1
fi

# If already open and backend alive, just focus existing window (unless --restart)
EXISTING_WID="$(DISPLAY="${DISPLAY:-:0}" wmctrl -lx 2>/dev/null | awk 'tolower($0) ~ /bonjohr-optimizer/ {print $1; exit}' || true)"
if [[ "$FORCE_RESTART" == "0" && -n "$EXISTING_WID" && -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    DISPLAY="${DISPLAY:-:0}" wmctrl -i -a "$EXISTING_WID" 2>/dev/null || true
    exit 0
  fi
fi

# Tray reopen mode: reuse running backend without restarting it
REUSE_BACKEND=0
if [[ "${1:-}" == "--reopen" && -f "$PID_FILE" && -f "$INFO_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    if read -r STATUS P T <"$INFO_FILE" 2>/dev/null && [[ "$STATUS" == "READY" && -n "$P" && -n "$T" ]]; then
      REUSE_BACKEND=1
      PORT="$P"
      TOKEN="$T"
      SERVER_PID="$OLD_PID"
    fi
  fi
fi

if [[ "$REUSE_BACKEND" == "0" ]]; then
  # Close any orphaned bonjohr-optimizer window whose backend died
  if [[ -n "$EXISTING_WID" ]]; then
    DISPLAY="${DISPLAY:-:0}" wmctrl -i -c "$EXISTING_WID" 2>/dev/null || true
    for _ in $(seq 1 20); do
      DISPLAY="${DISPLAY:-:0}" wmctrl -lx 2>/dev/null | grep -qi 'bonjohr-optimizer' || break
      sleep 0.1
    done
  fi

  # Stop previous backend cleanly if still running
  if [[ -f "$PID_FILE" ]]; then
    OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
      kill "$OLD_PID" 2>/dev/null || true
      sleep 0.2
    fi
  fi

  rm -f "$INFO_FILE"
  setsid python3 "$APP_DIR/app.py" </dev/null >"$INFO_FILE" 2>&1 &
  SERVER_PID=$!
  echo "$SERVER_PID" >"$PID_FILE"

  PORT=""
  TOKEN=""
  for _ in $(seq 1 50); do
    if read -r STATUS P T <"$INFO_FILE" 2>/dev/null && [[ "$STATUS" == "READY" && -n "$P" && -n "$T" ]]; then
      PORT="$P"
      TOKEN="$T"
      break
    fi
    sleep 0.1
  done

  if [[ -z "$PORT" || -z "$TOKEN" ]]; then
    echo "Failed to start Bonjohr Optimizer backend:" >&2
    cat "$INFO_FILE" >&2 || true
    exit 1
  fi
fi

cleanup() {
  # Only kill backend if it is still running AND we aren't leaving it alive in tray mode
  if [[ "$REUSE_BACKEND" == "0" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
    if ! pgrep -f 'tray_helper\.py' >/dev/null 2>&1; then
      kill "$SERVER_PID" 2>/dev/null || true
    fi
  fi
}
trap cleanup EXIT INT TERM

URL="http://127.0.0.1:${PORT}/?token=${TOKEN}"
echo "Bonjohr Optimizer running at http://127.0.0.1:${PORT}"

# Normal centered window (not full height / maximized)
WIN_W=1160
WIN_H=700
SCREEN_W=1920
SCREEN_H=1080
if command -v kscreen-doctor >/dev/null 2>&1; then
  GEOM="$(kscreen-doctor -o 2>/dev/null | grep -oE '[0-9]{3,5}x[0-9]{3,5}' | head -n1 || true)"
  if [[ "$GEOM" =~ ^([0-9]+)x([0-9]+)$ ]]; then
    SCREEN_W="${BASH_REMATCH[1]}"
    SCREEN_H="${BASH_REMATCH[2]}"
  fi
fi
POS_X=$(( (SCREEN_W - WIN_W) / 2 ))
POS_Y=$(( (SCREEN_H - WIN_H) / 2 ))
(( POS_X < 20 )) && POS_X=20
(( POS_Y < 20 )) && POS_Y=20

# Dedicated Chrome app profile inside Flatpak config dir so normal Chrome stays untouched
PROFILE_DIR="$HOME/.var/app/com.google.Chrome/config/bonjohr-profile"
mkdir -p "$PROFILE_DIR/Default"
PREFS_FILE="$PROFILE_DIR/Default/Preferences"
python3 - "$PREFS_FILE" "$POS_X" "$POS_Y" "$WIN_W" "$WIN_H" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
x, y, w, h = map(int, sys.argv[2:6])
data = {}
if p.exists():
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        data = {}
data.setdefault("browser", {})["window_placement"] = {
    "left": x,
    "top": y,
    "right": x + w,
    "bottom": y + h,
    "maximized": False,
}
data["browser"]["custom_chrome_frame"] = True
p.write_text(json.dumps(data), encoding="utf-8")
PY

if command -v flatpak >/dev/null 2>&1 && flatpak info com.google.Chrome >/dev/null 2>&1; then
  flatpak run com.google.Chrome \
    --ozone-platform=x11 \
    --class=bonjohr-optimizer \
    --user-data-dir="$PROFILE_DIR" \
    --app="$URL" \
    --window-size="${WIN_W},${WIN_H}" \
    --window-position="${POS_X},${POS_Y}" \
    --disable-extensions \
    --disable-background-networking \
    --disable-component-update \
    --disable-domain-reliability \
    --disable-features=Translate,OptimizationHints,MediaRouter,BackForwardCache \
    --disable-sync \
    --disable-default-apps \
    --metrics-recording-only \
    --no-pings \
    --process-per-site \
    --js-flags=--max-old-space-size=128 \
    --no-first-run \
    --no-default-browser-check
else
  xdg-open "$URL" >/dev/null 2>&1 &
  wait "$SERVER_PID"
fi
