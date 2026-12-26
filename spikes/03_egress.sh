#!/usr/bin/env bash
# Spike 3: lock the llm Sprite's egress down to the connector gateway, and check
# that the outside world is unreachable while the gateway still works.
#
# Tries the strictest policy first (deny every domain). If that also cuts off
# the gateway, falls back to allowing only sprite.internal.
source "$(dirname "$0")/lib.sh"
log 03_egress
# The OpenRouter gateway base from spike 1; without it, the gateway list stands in.
if [ -s "$LOG_DIR/openrouter.gw" ]; then
  gw_check="$(cat "$LOG_DIR/openrouter.gw")/models"
else
  gw_check="http://sprite.internal/v1/gateway/list"
fi

STRICT='{"rules":[{"domain":"*","action":"deny"}]}'
GATEWAY_ONLY='{"rules":[{"domain":"sprite.internal","action":"allow"}]}'

say "$LLM before any policy"
fly sprites network-policy show -o "$ORG" "$LLM" || true

try_policy() {
  local name=$1 policy=$2
  say "policy $name: $policy"
  timed "set policy $name" sh -c "echo '$policy' | fly sprites network-policy set -o '$ORG' '$LLM' --file - --yes"
  timed "first exec after policy" sx "$LLM" 'echo awake'
  run_inside "$LLM" egress.sh GW_CHECK="$gw_check" | tee "$LOG_DIR/03_egress_$name.txt"
  grep -E '^gateway check' "$LOG_DIR/03_egress_$name.txt" | grep -q ' 200'
}

if try_policy strict "$STRICT"; then
  echo "RESULT spike 3: the gateway works even under deny-all; use deny-all for the Reader and Planner"
elif try_policy gateway_only "$GATEWAY_ONLY"; then
  echo "RESULT spike 3: deny-all cuts the gateway; allow-only-sprite.internal keeps it"
else
  echo "RESULT spike 3: FAILED, neither policy keeps the gateway working"
fi

say "policy now on $LLM"
fly sprites network-policy show -o "$ORG" "$LLM"

if fly sprites grants list -o "$ORG" 2>/dev/null | grep -q gate-to-llm; then
  say "inbound service call gate -> llm still works under the policy?"
  sx "$GATE" "curl -sS -m 30 -w ' [%{http_code}]' http://echo--$LLM.sprite.internal/; echo"
fi
