#!/usr/bin/env bash
# Copy the real walletguard package and the demo agent into the function bundle.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf api/_lib && mkdir -p api/_lib
cp -r ../src/walletguard api/_lib/walletguard
cp -r ../arena_agent api/_lib/arena_agent
find api/_lib -name '__pycache__' -prune -exec rm -rf {} +
echo "synced $(find api/_lib -name '*.py' | wc -l) python files"
