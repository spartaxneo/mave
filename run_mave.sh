#!/usr/bin/env bash
set -euo pipefail

PORT="${1:-9000}"
BACKEND_PORT=8787
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

export OS1_DEV_NO_AUTH="${OS1_DEV_NO_AUTH:-1}"

echo "=========================================================="
echo "  MAVE 1.0 — Unified Voice & Cognitive Personal OS"
echo "  Web UI (Vite HMR):  http://localhost:${PORT}"
echo "  Backend (Reload):   http://127.0.0.1:${BACKEND_PORT}"
echo "  ASR Engine (Wispr): http://127.0.0.1:7860"
echo "  Health Check:       http://localhost:${PORT}/health"
echo "  Realtime State Bus: ws://localhost:${PORT}/mave/events"
echo "=========================================================="

cleanup() {
  echo ""
  echo "Shutting down Mave services..."
  kill $(jobs -p) 2>/dev/null || true
  exit 0
}
trap cleanup SIGINT SIGTERM EXIT

# 1. Start Wispr Flow ASR if not already running on 7860
if ! lsof -i :7860 >/dev/null 2>&1; then
  if [[ -f "${DIR}/asr_wispr_flow/run.sh" ]]; then
    echo "Starting Wispr Flow ASR engine on 7860..."
    bash "${DIR}/asr_wispr_flow/run.sh" &
  fi
fi

# 2. Start Python Orchestrator with WatchFiles auto-reload
cd "${DIR}/os1-her/services/orchestrator"
uv run uvicorn os1_orchestrator.app:app --host 127.0.0.1 --port "${BACKEND_PORT}" --reload &

# 3. Start Vite dev server with React Fast Refresh / HMR on port 9000
cd "${DIR}/os1-her"
npx vite --config apps/desktop/vite.web.config.ts --port "${PORT}" &

wait
