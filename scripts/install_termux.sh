#!/usr/bin/env bash
# GravBox One-Click Installer for Android Termux (Mode B: Local Server + Optional PWA Node)
#
# Usage:
#   bash scripts/install_termux.sh [--backend agy|claude|codex|opencode|zcode|dsh|skip] [--pip-index-url URL] [--skip-pkg] [--force]
#
# Notes:
#   - Install Termux from F-Droid or official GitHub releases (NOT Google Play). No Termux:API needed.
#   - Google officially ships Antigravity CLI (`agy`) as a native Bionic `android_arm64` binary.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${GRAVBOX_VENV_DIR:-${REPO_DIR}/venv}"
BACKEND="${GRAVBOX_BACKEND:-}"
SKIP_PKG=0
FORCE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backend|-b)
      BACKEND="${2:-}"
      shift 2
      ;;
    --venv)
      VENV_DIR="${2:-}"
      shift 2
      ;;
    --pip-index-url)
      export PIP_INDEX_URL="${2:-}"
      shift 2
      ;;
    --skip-pkg)
      SKIP_PKG=1
      shift
      ;;
    --force)
      FORCE=1
      shift
      ;;
    --help|-h)
      echo "Usage: bash scripts/install_termux.sh [--backend agy|claude|codex|opencode|zcode|dsh|skip] [--venv DIR] [--pip-index-url URL] [--skip-pkg] [--force]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

IS_TERMUX=0
if [[ -n "${TERMUX_VERSION:-}" ]] || [[ "${PREFIX:-}" == *com.termux* ]] || [[ -d "/data/data/com.termux" ]]; then
  IS_TERMUX=1
fi

if [[ "${IS_TERMUX}" -ne 1 && "${FORCE}" -ne 1 ]]; then
  echo "WARNING: Android Termux environment was not detected (TERMUX_VERSION / PREFIX unset)." >&2
  echo "         Pass --force to continue anyway, or see docs/DEPLOYMENT.md for Linux systemd servers." >&2
  exit 1
fi

echo "========================================================"
echo "  GravBox Android Termux Installer (Mode B + Mobile PWA)"
echo "========================================================"
echo "Repo directory : ${REPO_DIR}"
echo "Virtualenv dir : ${VENV_DIR}"
echo ""

echo "[1/6] Installing Termux system packages..."
if [[ "${SKIP_PKG}" -eq 1 ]]; then
  echo "  -> Skipped pkg install (--skip-pkg)"
elif command -v pkg >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  DPKG_OPTS=(-o Dpkg::Options::="--force-confdef" -o Dpkg::Options::="--force-confold")
  pkg update -y
  pkg upgrade -y "${DPKG_OPTS[@]}"
  # `clang` is included so `pycryptodome` (required by `lark-oapi`) compiles cleanly on android_arm64.
  pkg install -y "${DPKG_OPTS[@]}" python git curl openssl clang android-tools
else
  echo "  -> 'pkg' command not found; ensure python, git, curl, openssl, clang, adb are installed."
fi

echo ""
echo "[2/6] Configuring PATH (~/.local/bin & \$PREFIX/bin) & Termux external-apps bridge..."
mkdir -p "${HOME}/.local/bin"
export PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
export TMPDIR="${TMPDIR:-${PREFIX}/tmp}"
mkdir -p "${TMPDIR}" 2>/dev/null || true
export PATH="${HOME}/.local/bin:${PREFIX}/bin:${PATH}"
PROFILE_LINE='export PATH="$HOME/.local/bin:$PREFIX/bin:$PATH"'
for rc in "${HOME}/.bashrc" "${HOME}/.profile"; do
  if [[ -f "${rc}" ]]; then
    if ! grep -Fq '.local/bin' "${rc}" 2>/dev/null; then
      printf '\n%s\n' "${PROFILE_LINE}" >> "${rc}"
    fi
  fi
done
if [[ ! -f "${HOME}/.bashrc" ]]; then
  printf '%s\n' "${PROFILE_LINE}" > "${HOME}/.bashrc"
fi
if [[ "${IS_TERMUX}" -eq 1 ]]; then
  mkdir -p "${HOME}/.termux"
  TERMUX_PROPS="${HOME}/.termux/termux.properties"
  touch "${TERMUX_PROPS}"
  if grep -qE '^[[:space:]#]*allow-external-apps[[:space:]]*=' "${TERMUX_PROPS}" 2>/dev/null; then
    sed -i 's/^[[:space:]#]*allow-external-apps[[:space:]]*=.*/allow-external-apps=true/' "${TERMUX_PROPS}"
  else
    printf '\nallow-external-apps=true\n' >> "${TERMUX_PROPS}"
  fi
  if command -v termux-reload-settings >/dev/null 2>&1; then
    termux-reload-settings || true
  fi
  echo "  -> Enabled allow-external-apps=true in ${TERMUX_PROPS} (for GravBox APK one-tap launch)"
fi

echo ""
echo "[3/6] Choosing & installing CLI Agent backend..."
if [[ -z "${BACKEND}" ]]; then
  if [[ -t 0 ]]; then
    echo "Select a CLI Agent backend to install / prepare:"
    echo "  1) agy      — Google Antigravity CLI (native Bionic android_arm64) [recommended]"
    echo "  2) claude   — Anthropic Claude Code CLI (via npm)"
    echo "  3) codex    — OpenAI Codex CLI (via npm)"
    echo "  4) opencode — OpenCode CLI"
    echo "  5) zcode    — Z.ai / Zhipu ZCode CLI (via npm)"
    echo "  6) dsh      — DeepSeek Harness CLI"
    echo "  7) skip     — Already installed / install later"
    read -r -p "Choice [1]: " choice
    case "${choice:-1}" in
      1|agy) BACKEND="agy" ;;
      2|claude) BACKEND="claude" ;;
      3|codex) BACKEND="codex" ;;
      4|opencode) BACKEND="opencode" ;;
      5|zcode) BACKEND="zcode" ;;
      6|dsh) BACKEND="dsh" ;;
      7|skip) BACKEND="skip" ;;
      *) echo "Invalid choice: ${choice}" >&2; exit 1 ;;
    esac
  else
    BACKEND="agy"
  fi
fi

install_npm_if_needed() {
  if ! command -v npm >/dev/null 2>&1; then
    if command -v pkg >/dev/null 2>&1 && [[ "${SKIP_PKG}" -ne 1 ]]; then
      echo "  -> Installing nodejs-lts for npm CLI..."
      pkg install -y nodejs-lts
    else
      echo "  ! npm not found. Install nodejs-lts via 'pkg install nodejs-lts' first." >&2
      return 1
    fi
  fi
}

case "${BACKEND}" in
  agy)
    echo "  -> Installing official Google Antigravity CLI (agy, native android_arm64 Bionic)..."
    curl -fsSL https://antigravity.google/cli/install.sh | bash
    ;;
  claude)
    echo "  -> Installing Anthropic Claude Code CLI..."
    install_npm_if_needed && npm install -g @anthropic-ai/claude-code
    ;;
  codex)
    echo "  -> Installing OpenAI Codex CLI..."
    install_npm_if_needed && npm install -g @openai/codex
    ;;
  opencode)
    echo "  -> Installing OpenCode CLI (native Termux package preferred)..."
    if command -v pkg >/dev/null 2>&1 && [[ "${SKIP_PKG}" -ne 1 ]] && pkg install -y -o Dpkg::Options::="--force-confdef" -o Dpkg::Options::="--force-confold" opencode; then
      echo "  -> Installed native Termux opencode package."
    elif ! curl -fsSL https://opencode.ai/install | bash; then
      echo "  ! Direct installer failed; trying npm fallback..."
      install_npm_if_needed && npm install -g opencode-ai
    fi
    ;;
  zcode)
    echo "  -> Installing ZCode CLI..."
    install_npm_if_needed && npm install -g @zhipu-ai/zcode || echo "  ! Install zcode using your provider's official package and ensure 'zcode' is in PATH."
    ;;
  dsh)
    echo "  -> DeepSeek Harness (dsh): ensure the 'dsh' binary is placed in ~/.local/bin/dsh (chmod +x) and set DEEPSEEK_API_KEY."
    ;;
  skip)
    echo "  -> Skipped CLI backend installation."
    ;;
  *)
    echo "  ! Unknown backend '${BACKEND}'; skipping CLI installation."
    ;;
esac

echo ""
echo "[4/6] Creating Python virtual environment & installing dependencies..."
python3 -m venv "${VENV_DIR}"
PIP_ARGS=()
if [[ -n "${PIP_INDEX_URL:-}" ]]; then
  PIP_ARGS+=(-i "${PIP_INDEX_URL}")
fi
"${VENV_DIR}/bin/pip" install --upgrade pip "${PIP_ARGS[@]}" || true
if ! "${VENV_DIR}/bin/pip" install -r "${REPO_DIR}/requirements.txt" "${PIP_ARGS[@]}"; then
  echo "  ! pip install failed (pycryptodome compiles from source on android_arm64)." >&2
  echo "  ! If pypi.org is slow/unreachable on your network, retry with a PyPI mirror:" >&2
  echo "    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple bash scripts/install_termux.sh --skip-pkg --backend skip" >&2
  exit 1
fi

echo ""
echo "[5/6] Generating Termux launcher script: ${REPO_DIR}/start_termux.sh ..."
START_SCRIPT="${REPO_DIR}/start_termux.sh"
cat > "${START_SCRIPT}" <<'EOF'
#!/usr/bin/env bash
# GravBox Android Termux Launcher (Mode B + Optional Mobile PWA Node)
# Usage:
#   bash start_termux.sh              # Start GravBox Feishu bot server (Mode B)
#   bash start_termux.sh --with-pwa   # Start PWA control panel (127.0.0.1:8765) + supervise bot.py if config.json exists
#   bash start_termux.sh --pwa-only   # Start PWA control panel only (configure/start bot.py from UI)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PY="${GRAVBOX_VENV_PY:-${SCRIPT_DIR}/venv/bin/python}"
if [[ ! -x "${VENV_PY}" ]]; then
  VENV_PY="$(command -v python3)"
fi

ENABLE_PWA="${GRAVBOX_ENABLE_PWA:-0}"
PWA_ONLY=0
PWA_PORT="${GRAVBOX_PWA_PORT:-8765}"

for arg in "$@"; do
  case "${arg}" in
    --with-pwa) ENABLE_PWA=1 ;;
    --pwa-only) ENABLE_PWA=1; PWA_ONLY=1 ;;
    --help|-h)
      echo "Usage: bash start_termux.sh [--with-pwa|--pwa-only]"
      exit 0
      ;;
  esac
done

export PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
export TMPDIR="${TMPDIR:-${PREFIX}/tmp}"
mkdir -p "${TMPDIR}" 2>/dev/null || true
export PATH="${HOME}/.local/bin:${PREFIX}/bin:${PATH}"
export GRAVBOX_SANDBOX_MODE="local"
export GRAVBOX_BASE_DIR="${GRAVBOX_BASE_DIR:-${SCRIPT_DIR}}"
export GRAVBOX_SPACES_DIR="${GRAVBOX_SPACES_DIR:-${SCRIPT_DIR}/spaces}"

WAKE_LOCKED=0

cleanup() {
  if [[ "${WAKE_LOCKED}" -eq 1 ]] && command -v termux-wake-unlock >/dev/null 2>&1; then
    termux-wake-unlock || true
  fi
}
trap cleanup EXIT INT TERM

if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock && WAKE_LOCKED=1 || true
  echo "[GravBox] Acquired Termux wake-lock."
fi

cd "${SCRIPT_DIR}"

if [[ "${ENABLE_PWA}" == "1" ]]; then
  if command -v curl >/dev/null 2>&1 && curl -fsS --max-time 1 "http://127.0.0.1:${PWA_PORT}/api/state" >/dev/null 2>&1; then
    echo "[GravBox] Local Mobile PWA node already running at http://127.0.0.1:${PWA_PORT}"
    exit 0
  fi
  PWA_CMD=("${VENV_PY}" -m gravbox.mobile_node --host 127.0.0.1 --port "${PWA_PORT}" --base-dir "${SCRIPT_DIR}")
  if [[ "${PWA_ONLY}" -eq 0 && -f "${SCRIPT_DIR}/config.json" ]]; then
    PWA_CMD+=(--auto-start-server)
    echo "[GravBox] Starting local Mobile PWA supervisor + GravBox server at http://127.0.0.1:${PWA_PORT} ..."
  else
    echo "[GravBox] Starting local Mobile PWA node at http://127.0.0.1:${PWA_PORT} (configure & start bot.py in UI)..."
  fi
  "${PWA_CMD[@]}"
else
  echo "[GravBox] Starting GravBox server (sandbox_mode=local)..."
  "${VENV_PY}" "${SCRIPT_DIR}/bot.py"
fi
EOF
chmod +x "${START_SCRIPT}"
if command -v termux-fix-shebang >/dev/null 2>&1; then
  termux-fix-shebang "${START_SCRIPT}"
elif [[ "${IS_TERMUX}" -eq 1 && -n "${PREFIX:-}" && -x "${PREFIX}/bin/bash" ]]; then
  sed -i "1s|^#!/usr/bin/env bash$|#!${PREFIX}/bin/bash|" "${START_SCRIPT}"
fi

echo ""
echo "[6/6] Initialization & Android 12+ Keep-Alive Reminders"
if [[ ! -f "${REPO_DIR}/config.json" ]]; then
  if [[ -t 0 ]]; then
    echo "No config.json found yet. Starting interactive wizard (sandbox_mode=local)..."
    init_backend="${BACKEND}"
    if [[ "${init_backend}" == "skip" || -z "${init_backend}" ]]; then
      init_backend="agy"
    fi
    "${VENV_DIR}/bin/python" "${REPO_DIR}/scripts/init_deploy.py" --sandbox-mode local --backend "${init_backend}" --base-dir "${REPO_DIR}" || true
  else
    echo "  -> Run next: ${VENV_DIR}/bin/python scripts/init_deploy.py --sandbox-mode local"
  fi
else
  echo "  -> Existing config.json preserved at ${REPO_DIR}/config.json"
fi

echo ""
echo "================ IMPORTANT ANDROID TIPS ================"
echo "1. Sign in to your CLI agent (e.g. 'agy login --no-browser' or set API key)."
echo "2. Start GravBox server:"
echo "     bash start_termux.sh              # Mode B (Feishu Bot Server)"
echo "     bash start_termux.sh --with-pwa   # Mode B + Mobile PWA (http://127.0.0.1:8765)"
echo "3. Disable Battery Optimization for 'Termux' (Unrestricted)."
echo "4. Android 12+ Phantom Process Killer (prevents signal 9 kills on child CLI processes):"
echo "   - Recommended: Enable Developer Options -> 'Disable child process restrictions', OR"
echo "   - Run once via ADB:"
echo '     adb shell "/system/bin/device_config set_sync_disabled_for_tests persistent; /system/bin/device_config put activity_manager max_phantom_processes 2147483647"'
echo "5. Local Wireless ADB (optional, for phone UI automation via /phone):"
echo "   Enable Wireless Debugging -> split-screen -> 'adb pair 127.0.0.1:<pair_port>' && 'adb connect 127.0.0.1:<port>'"
echo "See docs/ANDROID_TERMUX.md for the full dual-mode guide."
