#!/usr/bin/env bash
# Supervised virtual desktop + headful Chrome + x11vnc + noVNC stack for GravBox.
# All network ports bind strictly to 127.0.0.1 (never exposed publicly).

set -euo pipefail

DESKTOP_DIR="${GRAVBOX_DESKTOP_DIR:-/opt/gravbox-desktop}"
DISPLAY_NUM="${GRAVBOX_DISPLAY:-:99}"
SCREEN_RES="${GRAVBOX_SCREEN_RES:-1280x800x24}"
CDP_PORT="${GRAVBOX_CDP_PORT:-9222}"
VNC_PORT="${GRAVBOX_VNC_PORT:-5900}"
NOVNC_PORT="${GRAVBOX_NOVNC_PORT:-6080}"
CHROME_BIN="${GRAVBOX_CHROME_BIN:-$(command -v google-chrome || command -v chromium || command -v chromium-browser || true)}"

if [[ -z "${CHROME_BIN}" ]]; then
  echo "ERROR: No Chrome/Chromium binary found. Run sudo bash scripts/setup_desktop.sh first." >&2
  exit 1
fi

mkdir -p "${DESKTOP_DIR}/chrome-profile"
chmod 0700 "${DESKTOP_DIR}"

export DISPLAY="${DISPLAY_NUM}"
export HOME="${DESKTOP_DIR}"

PIDS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do
    kill "${pid}" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT TERM INT

echo "[desktop] Starting Xvfb ${DISPLAY_NUM} (${SCREEN_RES})..."
rm -f "/tmp/.X${DISPLAY_NUM#:}-lock"
Xvfb "${DISPLAY_NUM}" -screen 0 "${SCREEN_RES}" -ac +extension GLX +render -noreset &
PIDS+=($!)

for _ in $(seq 1 30); do
  if [[ -S "/tmp/.X11-unix/X${DISPLAY_NUM#:}" ]]; then
    break
  fi
  sleep 0.2
done

echo "[desktop] Starting openbox window manager..."
openbox &
PIDS+=($!)
sleep 0.5

echo "[desktop] Starting headful Chrome (CDP 127.0.0.1:${CDP_PORT})..."
"${CHROME_BIN}" \
  --no-sandbox \
  --disable-dev-shm-usage \
  --disable-gpu \
  --no-first-run \
  --no-default-browser-check \
  --window-position=0,0 \
  --window-size=1280,800 \
  --user-data-dir="${DESKTOP_DIR}/chrome-profile" \
  --remote-debugging-address=127.0.0.1 \
  --remote-debugging-port="${CDP_PORT}" \
  "about:blank" &
PIDS+=($!)

VNC_AUTH_ARGS=()
if [[ -f "${DESKTOP_DIR}/vnc.passwd" ]]; then
  VNC_AUTH_ARGS=(-rfbauth "${DESKTOP_DIR}/vnc.passwd")
else
  VNC_AUTH_ARGS=(-nopw)
fi

echo "[desktop] Starting x11vnc on 127.0.0.1:${VNC_PORT}..."
x11vnc -display "${DISPLAY_NUM}" -localhost -rfbport "${VNC_PORT}" -forever -shared -noxdamage "${VNC_AUTH_ARGS[@]}" -o "${DESKTOP_DIR}/x11vnc.log" &
PIDS+=($!)

if [[ -d /usr/share/novnc ]] && command -v websockify >/dev/null 2>&1; then
  echo "[desktop] Starting noVNC on 127.0.0.1:${NOVNC_PORT} -> 127.0.0.1:${VNC_PORT}..."
  websockify --web /usr/share/novnc "127.0.0.1:${NOVNC_PORT}" "127.0.0.1:${VNC_PORT}" &
  PIDS+=($!)
else
  echo "[desktop] WARN: novnc/websockify not found; skipping web VNC bridge."
fi

echo "[desktop] Stack online (DISPLAY=${DISPLAY_NUM}, CDP=127.0.0.1:${CDP_PORT}, VNC=127.0.0.1:${VNC_PORT}, noVNC=127.0.0.1:${NOVNC_PORT})."
wait -n
