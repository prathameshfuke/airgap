#!/usr/bin/env bash
# Air-gap mode: serve models on this machine only. Usage: scripts/start_ollama.sh [model ...]
set -euo pipefail
command -v ollama >/dev/null || { curl -fsSL https://ollama.com/install.sh | sh; }
export OLLAMA_HOST=127.0.0.1:11434 OLLAMA_CONTEXT_LENGTH="${OLLAMA_CONTEXT_LENGTH:-16384}" OLLAMA_FLASH_ATTENTION=1 \
       OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_KEEP_ALIVE=2h OLLAMA_NUM_PARALLEL=1
if ! curl -s "http://$OLLAMA_HOST/api/version" >/dev/null; then
  nohup ollama serve > /tmp/ollama.log 2>&1 &
  until curl -s "http://$OLLAMA_HOST/api/version" >/dev/null; do sleep 1; done
fi
for m in "${@:-}"; do [ -n "$m" ] && ollama pull "$m"; done
ollama list
