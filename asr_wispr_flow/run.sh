#!/usr/bin/env bash
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR"

echo "=========================================================="
echo "  Wispr Flow — SOTA Real-Time ASR & Translation Server"
echo "  Model: Phonon-2 SOTA FastConformer-TDT (Apple Silicon MLX)"
echo "  VAD:   Silero VAD v6 ONNX (Zero-Clip Lookback)"
echo "  URL:   http://127.0.0.1:7860"
echo "=========================================================="

exec "$DIR/.venv/bin/uvicorn" server:app --host 127.0.0.1 --port 7860 --log-level info
