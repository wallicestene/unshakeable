#!/bin/sh
# Runs inside a Sprite: one tiny chat completion through the OpenRouter connector.
#   GW     gateway base, including any version prefix (from connector.sh)
#   MODEL  OpenRouter model id
set -u
: "${GW:?}" "${MODEL:?}"
body=$(printf '{"model":"%s","max_tokens":8,"messages":[{"role":"user","content":"Reply with the single word: pong"}]}' "$MODEL")
t0=$(date +%s%N)
resp=$(curl -sS -m 60 "$GW/chat/completions" -H 'Content-Type: application/json' -d "$body")
t1=$(date +%s%N)
printf "%s\n" "$resp" | jq '{model, reply: .choices[0].message.content, usage, error}' 2>/dev/null || printf "%s\n" "$resp" | head -c 500
echo "TIME chat: $(( (t1 - t0) / 1000000 )) ms"
