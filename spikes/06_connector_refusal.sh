#!/usr/bin/env bash
# Spike 6: connector policies refuse the wrong Sprite.
#   the llm Sprite must not reach Box or AgentMail
#   the gate Sprite must not reach OpenRouter (the Gate has no LLM)
# Calls the real gateway URLs saved by spikes 1 and 2, from the Sprite that must be refused.
source "$(dirname "$0")/lib.sh"
log 06_connector_refusal
box_gw=$(cat "$LOG_DIR/box.gw")
or_gw=$(cat "$LOG_DIR/openrouter.gw")

refused() {  # refused <sprite> <url>
  sx "$1" "curl -sS -m 30 -o /tmp/r -w 'http %{http_code}: ' '$2'; head -c 200 /tmp/r; echo; rm -f /tmp/r"
}

say "$LLM looks up Box and AgentMail (expect restricted)"
run_inside "$LLM" connector.sh CONNECTOR=box PROBE=/users/me PREFIXES="/2.0"
run_inside "$LLM" connector.sh CONNECTOR=agentmail PROBE=/inboxes PREFIXES="/v0"

say "$LLM calls the Box gateway URL directly (expect 403)"
refused "$LLM" "$box_gw/users/me"

say "$GATE calls the OpenRouter gateway URL directly (expect 403)"
refused "$GATE" "$or_gw/models"

say "the laptop calls the gateway (expect refused: no Sprite identity)"
curl -sS -m 30 -o /dev/null -w 'http %{http_code}\n' "$or_gw/models" || echo "laptop: not reachable (sprite.internal only resolves inside a Sprite)"
echo "RESULT spike 6: every call above should be refused"
