#!/usr/bin/env bash
# Install and initialize the GravBox Owner-only Virtual Desktop & Graphical Browser stack:
#   Xvfb + openbox + Headful Chrome (CDP 127.0.0.1:9222) + x11vnc + noVNC + xdotool + scrot + Playwright.
#
# Run as root on Ubuntu/Debian Linux:
#   sudo bash scripts/setup_desktop.sh [--venv /opt/feishu-agy/venv]

set -euo pipefail

DESKTOP_DIR="${GRAVBOX_DESKTOP_DIR:-/opt/gravbox-desktop}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${GRAVBOX_VENV:-${REPO_DIR}/venv}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --venv)
      VENV_DIR="${2:-}"
      shift 2
      ;;
    --desktop-dir)
      DESKTOP_DIR="${2:-}"
      shift 2
      ;;
    --help|-h)
      echo "Usage: sudo bash scripts/setup_desktop.sh [--venv /path/to/venv] [--desktop-dir /opt/gravbox-desktop]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: Please run as root (sudo bash scripts/setup_desktop.sh)." >&2
  exit 1
fi

echo "[1/5] Installing Xvfb, openbox, x11vnc, noVNC, xdotool, scrot, xclip, CJK fonts..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq xvfb openbox x11vnc novnc websockify xdotool scrot xclip fonts-noto-cjk

if ! command -v google-chrome >/dev/null 2>&1 && ! command -v chromium >/dev/null 2>&1 && ! command -v chromium-browser >/dev/null 2>&1; then
  echo "  Installing chromium browser..."
  apt-get install -y -qq chromium || apt-get install -y -qq chromium-browser || true
fi

echo "[2/5] Installing Playwright & Pillow into ${VENV_DIR}..."
if [[ -x "${VENV_DIR}/bin/pip" ]]; then
  "${VENV_DIR}/bin/pip" install -q playwright pillow
else
  echo "  WARN: ${VENV_DIR}/bin/pip not found; install manually via: pip install playwright pillow"
fi

echo "[3/5] Preparing locked desktop data dir (${DESKTOP_DIR}, 0700 root:root) and VNC password..."
mkdir -p "${DESKTOP_DIR}/chrome-profile"
chown -R root:root "${DESKTOP_DIR}"
chmod 0700 "${DESKTOP_DIR}"

if [[ ! -f "${DESKTOP_DIR}/vnc.passwd" ]]; then
  VNC_PW="$(python3 -c 'import secrets, string; a = string.ascii_letters + string.digits; print("".join(secrets.choice(a) for _ in range(16)))')"
  x11vnc -storepasswd "${VNC_PW}" "${DESKTOP_DIR}/vnc.passwd" >/dev/null 2>&1
  printf '%s\n' "${VNC_PW}" > "${DESKTOP_DIR}/vnc_password.txt"
  chmod 0600 "${DESKTOP_DIR}/vnc.passwd" "${DESKTOP_DIR}/vnc_password.txt"
  echo "  ✓ Generated random VNC password (saved in ${DESKTOP_DIR}/vnc_password.txt, 0600)"
fi

echo "[4/5] Installing gravbox-desktop.service..."
chmod 0755 "${REPO_DIR}/scripts/desktop_stack.sh"
sed "s|/opt/feishu-agy|${REPO_DIR}|g" "${REPO_DIR}/deploy/gravbox-desktop.service" > /etc/systemd/system/gravbox-desktop.service
systemctl daemon-reload
systemctl enable --now gravbox-desktop.service
sleep 3

echo "[5/5] Done! Service status: $(systemctl is-active gravbox-desktop.service || true)"
echo ""
echo "Next steps:"
echo "  1. Enable the Owner-only plugin:  cp plugins/desktop.example.py plugins/desktop.py && chmod 0600 plugins/desktop.py"
echo "  2. Restart GravBox service:       sudo systemctl restart feishu-agy.service"
echo "  3. Live view / manual login via SSH tunnel (no public port exposed!):"
echo "       ssh -L 6080:127.0.0.1:6080 root@<YOUR_SERVER>"
echo "       Open http://127.0.0.1:6080/vnc.html  (password in ${DESKTOP_DIR}/vnc_password.txt)"
