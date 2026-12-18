#!/usr/bin/env bash
# Vesper for Linux: the floating voice companion for Agent Player. ./vesper.sh help lists commands.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
if [ ! -f .venv/.vesper-deps ] || [ requirements-vesper.txt -nt .venv/.vesper-deps ]; then
  .venv/bin/pip install -q -r requirements-vesper.txt
  touch .venv/.vesper-deps
fi
exec .venv/bin/python -m vesper_linux "$@"
