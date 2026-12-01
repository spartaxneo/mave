#!/usr/bin/env bash
# ==============================================================================
# MAVE 1.0 — Universal One-Click Installer & Launcher (macOS & Linux)
#
# Transforms any laptop, desktop, or server into a Mave AI node in seconds.
# Installs zero-config environment, bootstraps the mobile-capable primary brain,
# and starts Mave's voice-first OS.
# ==============================================================================

set -euo pipefail

BOLD="\033[1m"
CORAL="\033[38;2;205;79;51m"
GREEN="\033[38;2;52;211;153m"
RESET="\033[0m"

echo -e "${CORAL}${BOLD}"
cat << "EOF"
  __  __     ___     __   __  _____ 
 |  \/  |   /   \   \ \ / / | ____|
 | |\/| |  / /_\ \   \ V /  |  _|  
 | |  | | / _____ \   | |   | |___ 
 |_|  |_|/_/     \_\  |_|   |_____|
EOF
echo -e "${RESET}${BOLD}Voice-First Personal Operating System & Companion${RESET}\n"

# 1. Detect OS and Architecture
OS="$(uname -s)"
ARCH="$(uname -m)"
echo -e "● Target Platform: ${BOLD}${OS} (${ARCH})${RESET}"

MAVE_HOME="${HOME}/.mave"
mkdir -p "${MAVE_HOME}/bin" "${MAVE_HOME}/models" "${MAVE_HOME}/data" "${MAVE_HOME}/logs"

# 2. Ensure `uv` is available for zero-dependency Python management
if ! command -v uv &> /dev/null; then
    echo -e "● Installing high-performance runtime manager (uv)..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"
fi

if ! command -v uv &> /dev/null; then
    echo -e "\033[31mError: uv could not be installed automatically. Please install uv from https://astral.sh\033[0m"
    exit 1
fi
echo -e "● Runtime Manager: ${GREEN}✓ uv $(uv --version | head -n1)${RESET}"

# 3. Locate Source Directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ORCHESTRATOR_DIR="${SCRIPT_DIR}/os1-her/services/orchestrator"

if [ ! -d "${ORCHESTRATOR_DIR}" ]; then
    # Fallback if installed standalone in ~/.mave/app
    ORCHESTRATOR_DIR="${MAVE_HOME}/app/services/orchestrator"
fi

if [ -d "${ORCHESTRATOR_DIR}" ]; then
    echo -e "● Setting up Mave Python Environment & Dependencies..."
    cd "${ORCHESTRATOR_DIR}"
    uv sync
fi

# 4. Create Global `mave` Command Shortcut
GLOBAL_BIN="/usr/local/bin"
USER_BIN="${HOME}/.local/bin"
TARGET_BIN="${USER_BIN}"
if [ -w "${GLOBAL_BIN}" ]; then
    TARGET_BIN="${GLOBAL_BIN}"
fi
mkdir -p "${TARGET_BIN}"

cat << EOF > "${TARGET_BIN}/mave"
#!/usr/bin/env bash
MAVE_DIR="${SCRIPT_DIR}"
cd "\${MAVE_DIR}/os1-her/services/orchestrator"
export MAVE_DATA_DIR="\${HOME}/.mave"
echo -e "${CORAL}Starting MAVE 1.0 (PID \$\$)...${RESET}"
exec uv run uvicorn os1_orchestrator.app:app --host 0.0.0.0 --port \${1:-9000}
EOF
chmod +x "${TARGET_BIN}/mave"
echo -e "● Created global CLI: ${GREEN}✓ ${TARGET_BIN}/mave${RESET}"

# 5. Launch Mave
PORT=9000
echo -e "\n${GREEN}${BOLD}✓ Installation complete!${RESET}"
echo -e "● Mave is starting on port ${BOLD}${PORT}${RESET}..."
echo -e "● Local URL: ${BOLD}http://localhost:${PORT}${RESET}"
echo -e "● Mobile PWA: Open ${BOLD}http://\$(ipconfig getifaddr en0 2>/dev/null || hostname -I | awk '{print \$1}' 2>/dev/null || echo 'localhost'):${PORT}${RESET} on your phone\n"

if [ "${1:-}" != "--no-start" ]; then
    if command -v open &> /dev/null; then
        (sleep 2 && open "http://localhost:${PORT}") &
    elif command -v xdg-open &> /dev/null; then
        (sleep 2 && xdg-open "http://localhost:${PORT}") &
    fi
    exec "${TARGET_BIN}/mave" "${PORT}"
fi
