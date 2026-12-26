#!/usr/bin/env bash
# Spike 1: create a Sprite and call OpenRouter through the connector gateway.
source "$(dirname "$0")/lib.sh"
log 01_openrouter
MODEL=${MODEL:-meta-llama/llama-3.1-8b-instruct}

say "create $LLM (label llm)"
ensure_sprite "$LLM" llm
timed "first exec on $LLM" sx "$LLM" 'echo awake'

say "what is inside a Sprite"
run_inside "$LLM" probe.sh

say "OpenRouter connector, seen from $LLM"
out=$(run_inside "$LLM" connector.sh CONNECTOR=openrouter PROBE=/models PREFIXES="- /api/v1 /v1")
echo "$out"
gw=$(echo "$out" | awk '$1=="GATEWAY"{print $3}')
base=$(echo "$out" | awk '$1=="BASE"{print $3; exit}')
if [ -z "$gw" ] || [ -z "$base" ]; then
  echo "RESULT spike 1: FAILED, no working OpenRouter path through the gateway"; exit 1
fi
[ "$base" = "-" ] && base=""
echo "$gw$base" > "$LOG_DIR/openrouter.gw"

say "one tiny completion ($MODEL)"
run_inside "$LLM" chat.sh GW="$gw$base" MODEL="$MODEL"
echo "RESULT spike 1: see the reply above; gateway base saved to $LOG_DIR/openrouter.gw"
