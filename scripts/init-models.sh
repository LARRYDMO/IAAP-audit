#!/bin/sh
set -e

OLLAMA_HOST="${OLLAMA_URL:-http://ollama:11434}"
TEXT_MODEL="${OLLAMA_TEXT_MODEL:-qwen2.5:7b}"
VISION_MODEL="${OLLAMA_VISION_MODEL:-qwen2.5vl:7b}"

echo "Waiting for Ollama at ${OLLAMA_HOST}..."
until curl -sf "${OLLAMA_HOST}/api/tags" >/dev/null 2>&1; do
  sleep 2
done

if [ "${AIRGAPPED_MODE:-false}" = "true" ]; then
  echo "AIRGAPPED_MODE=true: skipping outbound model pulls; expecting pre-bundled weights in /models or ollama_models volume."
  exit 0
fi

for model in "$TEXT_MODEL" "$VISION_MODEL"; do
  echo "Pulling ${model}..."
  curl -sf -X POST "${OLLAMA_HOST}/api/pull" -d "{\"name\":\"${model}\"}" || true
done
echo "Model initialization complete."
