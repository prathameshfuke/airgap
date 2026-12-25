#!/usr/bin/env bash
# Install everything into .venv and build the UI. Needs internet once; nothing after this does.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null || pip install -q uv
[ -d .venv ] || uv venv -q --python 3.12 .venv   # rapidocr-onnxruntime has no wheels for newer Pythons
uv pip install -q --python .venv/bin/python -r requirements.txt
[ -f .env ] || cp .env.example .env
.venv/bin/python -m scripts.make_graphics
if [ -f frontend/package.json ]; then (cd frontend && npm install --no-audit --no-fund --loglevel=error && npm run build); fi
.venv/bin/python -m pytest -q
