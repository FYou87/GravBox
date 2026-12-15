#!/usr/bin/env bash
# Provision isolated low-privilege Linux user and sandbox directories for GravBox.
# Run as root on Ubuntu/Debian/RHEL Linux with systemd.

set -euo pipefail

BASE_DIR="${FEISHU_AGY_BASE_DIR:-/opt/feishu-agy}"
SPACES_DIR="${FEISHU_AGY_SPACES_DIR:-/opt/feishu-agy-spaces}"
GUEST_USER="${GUEST_USER:-agy-guest}"
GUEST_HOME="${GUEST_HOME:-/home/${GUEST_USER}}"
OWNER_AGY_BIN="${AGY_BIN:-/root/.local/bin/agy}"
GUEST_AGY_BIN="${GUEST_AGY_BIN:-/usr/local/bin/agy}"

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: Please run as root (sudo bash scripts/setup_guest.sh)." >&2
  exit 1
fi

echo "[1/5] Creating low-privilege sandbox user: ${GUEST_USER} (no sudo, nologin)..."
if ! id "${GUEST_USER}" >/dev/null 2>&1; then
  useradd --create-home --home-dir "${GUEST_HOME}" --shell /usr/sbin/nologin "${GUEST_USER}"
fi
chmod 0700 "${GUEST_HOME}"
chown -R "${GUEST_USER}:${GUEST_USER}" "${GUEST_HOME}"

echo "[2/5] Locking owner directory (${BASE_DIR}) and preparing guest spaces (${SPACES_DIR})..."
mkdir -p "${BASE_DIR}/media/inbox" "${BASE_DIR}/media/out"
chown -R root:root "${BASE_DIR}"
chmod 0700 "${BASE_DIR}"

mkdir -p "${SPACES_DIR}/users" "${SPACES_DIR}/groups"
chown root:root "${SPACES_DIR}" "${SPACES_DIR}/users" "${SPACES_DIR}/groups"
chmod 0711 "${SPACES_DIR}" "${SPACES_DIR}/users" "${SPACES_DIR}/groups"

echo "[3/5] Installing shared agy binary at ${GUEST_AGY_BIN}..."
if [[ -x "${OWNER_AGY_BIN}" ]]; then
  install -m 0755 -o root -g root "${OWNER_AGY_BIN}" "${GUEST_AGY_BIN}"
elif [[ -x "${GUEST_AGY_BIN}" ]]; then
  chmod 0755 "${GUEST_AGY_BIN}"
else
  echo "WARN: Could not find agy binary at ${OWNER_AGY_BIN} or ${GUEST_AGY_BIN}."
  echo "      Install Antigravity CLI first and copy the binary to ${GUEST_AGY_BIN} (0755)."
fi

echo "[4/5] Verifying systemd-run availability..."
if ! command -v systemd-run >/dev/null 2>&1; then
  echo "ERROR: systemd-run not found. This multi-user sandbox requires systemd." >&2
  exit 1
fi

echo "[5/5] Done! Next step: complete one-time OAuth login for ${GUEST_USER}:"
echo ""
echo "  su -s /bin/bash - ${GUEST_USER} -c '${GUEST_AGY_BIN} login --no-browser'"
echo ""
echo "Then copy config.example.json -> ${BASE_DIR}/config.json (chmod 0600), install"
echo "deploy/feishu-agy.service to /etc/systemd/system/, and start the service."
