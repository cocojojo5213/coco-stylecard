#!/bin/sh
# Coco StyleCard launcher for macOS / Linux: creates .venv on first run, then opens the web UI.
set -e
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
[ -x .venv/bin/python ] || "$PY" -m venv .venv
if ! cmp -s requirements.txt .venv/requirements.installed; then
  .venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt
  cp requirements.txt .venv/requirements.installed
fi
exec .venv/bin/python -m stylecard serve --open
