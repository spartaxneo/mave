#!/usr/bin/env bash
# ==============================================================================
# MAVE 1.0 — Distribution Packaging Script
# Compiles static web UI, validates TypeScript, and packages release tarballs.
# ==============================================================================

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="${ROOT_DIR}/dist"
OS1_DIR="${ROOT_DIR}/os1-her"

echo "=== MAVE 1.0 Packaging ==="
mkdir -p "${DIST_DIR}"

# 1. Typecheck and build UI
echo "● Building UI packages..."
cd "${OS1_DIR}"
npm run typecheck
npm run build

# 2. Build Mobile PWA Web Distribution
echo "● Building Standalone Web / PWA..."
npm run build:web || true

# 3. Create Distribution Archive
VERSION="1.0.0"
PLATFORM="$(uname -s | tr '[:upper:]' '[:lower:]')-$(uname -m)"
PACKAGE_NAME="mave-${VERSION}-${PLATFORM}"
PACKAGE_PATH="${DIST_DIR}/${PACKAGE_NAME}.tar.gz"

echo "● Packaging distribution into ${PACKAGE_PATH}..."
tar --exclude="node_modules" \
    --exclude=".venv" \
    --exclude="__pycache__" \
    --exclude=".git" \
    --exclude=".pytest_cache" \
    -czf "${PACKAGE_PATH}" \
    -C "${ROOT_DIR}" \
    install.sh \
    install.ps1 \
    AGENTS.md \
    run_mave.sh \
    os1-her

echo "✓ Packaging successful! Release artifact ready at: ${PACKAGE_PATH}"
