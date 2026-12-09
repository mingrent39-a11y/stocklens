#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
. .venv/bin/activate
pip install -q -r requirements.txt

exec uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8766}" --reload
