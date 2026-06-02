#!/bin/bash
set -euo pipefail

if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

VENDOR_DIR="${CLAUDE_PROJECT_DIR}/vendor"
MIGEN_DIR="${VENDOR_DIR}/migen"

mkdir -p "$VENDOR_DIR"

if [ -d "$MIGEN_DIR/.git" ]; then
  echo "migen reference repo already present, skipping clone"
else
  echo "Cloning m-labs/migen reference repo into vendor/migen..."
  git clone --depth=1 https://github.com/m-labs/migen "$MIGEN_DIR"
  echo "migen reference repo cloned successfully"
fi
