#!/usr/bin/env sh
# Start Stocklens on a public interface.
#   PORT=22957 ./scripts/serve.sh
set -eu
cd "$(dirname "$0")/.."
exec python3 -m uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-22957}"
