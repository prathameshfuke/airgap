#!/usr/bin/env bash
# Models and app together on one GPU machine, for example a Kaggle notebook with 2x T4: nothing leaves the box at run time.
# Needs internet once, for the installs. Usage: bash scripts/one_box.sh
set -euo pipefail
cd "$(dirname "$0")/.."
unset MPLBACKEND PYTHONPATH PYTHONHOME  # notebook kernels set these for themselves
export OLLAMA_MODELS="${OLLAMA_MODELS:-/tmp/ollama-models}" OLLAMA_MAX_LOADED_MODELS=3
if ! node -e 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a>22||(a===22&&b>=12)?0:1)' 2>/dev/null; then
  v=v22.21.1
  curl -fsSL "https://nodejs.org/dist/$v/node-$v-linux-x64.tar.gz" | tar xz -C /usr/local --strip-components=1
fi
command -v zstd >/dev/null || { apt-get update -qq; apt-get install -y -qq zstd; }  # the Ollama installer needs it
bash scripts/start_ollama.sh qwen2.5:14b qwen2.5-coder:14b qwen2.5vl:7b nomic-embed-text
grep -v '^OLLAMA_BASE_URL' .env.example > .env
echo 'OLLAMA_BASE_URL=http://127.0.0.1:11434/v1' >> .env
bash scripts/setup_studio.sh
.venv/bin/python -m scripts.seed_demo_data
bash scripts/restart.sh
echo ONE_BOX_READY
