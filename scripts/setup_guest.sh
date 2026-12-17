#!/usr/bin/env bash
# Provision isolated low-privilege Linux user, sandbox directories, and shared CLI
# binaries for GravBox (supports agy, opencode, codex, claude, dsh, zcode, or all).
# Run as root on Ubuntu/Debian/RHEL Linux with systemd.

set -euo pipefail

BASE_DIR="${GRAVBOX_BASE_DIR:-${FEISHU_AGY_BASE_DIR:-/opt/feishu-agy}}"
SPACES_DIR="${GRAVBOX_SPACES_DIR:-${FEISHU_AGY_SPACES_DIR:-/opt/feishu-agy-spaces}}"
GUEST_USER="${GUEST_USER:-agy-guest}"
GUEST_HOME="${GUEST_HOME:-/home/${GUEST_USER}}"
BACKEND="${GRAVBOX_BACKEND:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backend|-b)
      BACKEND="${2:-}"
      shift 2
      ;;
    --base-dir)
      BASE_DIR="${2:-}"
      shift 2
      ;;
    --spaces-dir)
      SPACES_DIR="${2:-}"
      shift 2
      ;;
    --help|-h)
      echo "Usage: sudo bash scripts/setup_guest.sh [--backend agy|opencode|codex|claude|dsh|zcode|all] [--base-dir DIR] [--spaces-dir DIR]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: Please run as root (sudo bash scripts/setup_guest.sh)." >&2
  exit 1
fi

if [[ -z "${BACKEND}" ]]; then
  if [[ -t 0 ]]; then
    echo "Select primary CLI Agent backend to expose to the sandbox:"
    echo "  1) agy      — Google Antigravity CLI [default]"
    echo "  2) opencode — OpenCode CLI"
    echo "  3) codex    — OpenAI Codex CLI"
    echo "  4) claude   — Anthropic Claude Code CLI"
    echo "  5) dsh      — DeepSeek Harness CLI"
    echo "  6) zcode    — Z.ai / Zhipu ZCode CLI"
    echo "  7) all      — Detect & expose all installed CLIs"
    read -r -p "Choice [1]: " choice
    case "${choice:-1}" in
      1|agy) BACKEND="agy" ;;
      2|opencode) BACKEND="opencode" ;;
      3|codex) BACKEND="codex" ;;
      4|claude) BACKEND="claude" ;;
      5|dsh) BACKEND="dsh" ;;
      6|zcode) BACKEND="zcode" ;;
      7|all) BACKEND="all" ;;
      *) echo "Invalid choice: ${choice}" >&2; exit 1 ;;
    esac
  else
    BACKEND="agy"
  fi
fi

echo "[1/5] Creating low-privilege sandbox user: ${GUEST_USER} (no sudo, nologin)..."
if ! id "${GUEST_USER}" >/dev/null 2>&1; then
  useradd --create-home --home-dir "${GUEST_HOME}" --shell /usr/sbin/nologin "${GUEST_USER}"
fi
chmod 0700 "${GUEST_HOME}"
chown -R "${GUEST_USER}:${GUEST_USER}" "${GUEST_HOME}"

echo "[2/5] Locking owner directory (${BASE_DIR}) and preparing isolated spaces (${SPACES_DIR})..."
mkdir -p "${BASE_DIR}/media/inbox" "${BASE_DIR}/media/out"
chown -R root:root "${BASE_DIR}"
chmod 0700 "${BASE_DIR}"

mkdir -p "${SPACES_DIR}/users" "${SPACES_DIR}/groups"
chown root:root "${SPACES_DIR}" "${SPACES_DIR}/users" "${SPACES_DIR}/groups"
chmod 0711 "${SPACES_DIR}" "${SPACES_DIR}/users" "${SPACES_DIR}/groups"

expose_cli() {
  local name="$1"
  local target="/usr/local/bin/${name}"
  local src=""

  if [[ -x "${target}" ]]; then
    echo "  ✓ ${name}: already accessible at ${target}"
    return 0
  fi

  for cand in "/root/.local/bin/${name}" "/usr/bin/${name}" "$(command -v "${name}" 2>/dev/null || true)"; do
    if [[ -n "${cand}" && -x "${cand}" && "${cand}" != "${target}" ]]; then
      src="${cand}"
      break
    fi
  done

  if [[ -z "${src}" ]] && command -v npm >/dev/null 2>&1; then
    local npm_bin
    npm_bin="$(npm prefix -g 2>/dev/null || true)/bin/${name}"
    if [[ -x "${npm_bin}" ]]; then
      src="${npm_bin}"
    fi
  fi

  if [[ -z "${src}" ]]; then
    echo "  ! ${name}: binary not found yet. Install ${name} and link/copy it to ${target} (0755)."
    return 0
  fi

  # Resolve symlinks; copy native ELF binaries located under /root or /www so InaccessiblePaths never breaks EXEC (rc=203)
  local real_src
  real_src="$(readlink -f "${src}" 2>/dev/null || echo "${src}")"
  if [[ "${src}" == /root/* ]] || ([[ "${real_src}" == /www/* ]] && file -b "${real_src}" 2>/dev/null | grep -qi "ELF"); then
    install -m 0755 -o root -g root "${real_src}" "${target}"
    echo "  ✓ ${name}: installed copy ${real_src} -> ${target} (0755)"
  else
    ln -sf "${src}" "${target}"
    echo "  ✓ ${name}: linked ${target} -> ${src}"
  fi
}

echo "[3/5] Exposing CLI binary for backend=${BACKEND}..."
if [[ "${BACKEND}" == "all" ]]; then
  for b in agy opencode codex claude dsh zcode; do
    expose_cli "${b}"
  done
else
  expose_cli "${BACKEND}"
fi

echo "[4/5] Verifying systemd-run availability..."
if ! command -v systemd-run >/dev/null 2>&1; then
  echo "ERROR: systemd-run not found. This multi-user sandbox requires systemd." >&2
  exit 1
fi

echo "[5/5] Done! Complete one-time sandbox auth for ${GUEST_USER}:"
echo ""
case "${BACKEND}" in
  agy)
    echo "  su -s /bin/bash - ${GUEST_USER} -c '/usr/local/bin/agy login --no-browser'"
    ;;
  opencode)
    echo "  # Built-in free models work out of the box; optionally connect your own provider:"
    echo "  su -s /bin/bash - ${GUEST_USER} -c '/usr/local/bin/opencode --standalone auth login'"
    ;;
  codex)
    echo "  su -s /bin/bash - ${GUEST_USER} -c '/usr/local/bin/codex login'"
    echo "  # Or write OPENAI_API_KEY=... into ${GUEST_HOME}/.gravbox_guest.env (chmod 0600, chown ${GUEST_USER})"
    ;;
  claude)
    echo "  su -s /bin/bash - ${GUEST_USER} -c '/usr/local/bin/claude login'"
    echo "  # Or write ANTHROPIC_API_KEY=... into ${GUEST_HOME}/.gravbox_guest.env (chmod 0600, chown ${GUEST_USER})"
    ;;
  dsh)
    echo "  # Write DEEPSEEK_API_KEY=... into ${GUEST_HOME}/.gravbox_guest.env (chmod 0600, chown ${GUEST_USER})"
    echo "  # Example: printf 'DEEPSEEK_API_KEY=sk-xxx\\n' > ${GUEST_HOME}/.gravbox_guest.env && chown ${GUEST_USER}:${GUEST_USER} ${GUEST_HOME}/.gravbox_guest.env && chmod 0600 ${GUEST_HOME}/.gravbox_guest.env"
    ;;
  zcode)
    echo "  # Place ZCode credentials under ${GUEST_HOME}/.zcode/v2/ (chown -R ${GUEST_USER}:${GUEST_USER}) or write ZCODE_API_KEY=... into ${GUEST_HOME}/.gravbox_guest.env"
    ;;
  all)
    echo "  See docs/DEPLOYMENT.md for per-backend auth steps (agy / opencode / codex / claude / dsh / zcode)."
    ;;
esac
echo ""
echo "Next: run 'python3 scripts/init_deploy.py' (if not done yet) and enable systemd service."
