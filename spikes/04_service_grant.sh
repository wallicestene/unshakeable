#!/usr/bin/env bash
# Spike 4: Sprite-to-Sprite calls need a service grant, and only the granted direction works.
#
# Unshakeable's shape: the Gate calls the Reader and Planner; they never call the Gate.
#   llm Sprite  serves "echo"  on 8080; grant gate-to-llm lets label "gate" call it
#   gate Sprite serves "admin" on 8081; no grant, so the llm Sprite must be refused
source "$(dirname "$0")/lib.sh"
log 04_service_grant

serve() {  # serve <sprite> <service> <port> <text>
  fly sprites services register -o "$ORG" "$1" "$2" --port "$3" \
    --cmd "mkdir -p /tmp/www-$2 && echo $4 > /tmp/www-$2/index.html && exec python3 -m http.server $3 --directory /tmp/www-$2" \
    --description "Day 1 spike" || true
}
call() {   # call <from sprite> <service> <to sprite>
  sx "$1" "curl -sS -m 30 -w ' [http %{http_code}]' http://$2--$3.sprite.internal/; echo ' exit='\$?"
}

ensure_sprite "$LLM" llm
ensure_sprite "$GATE" gate

say "register services"
serve "$LLM" echo 8080 hello-from-llm
serve "$GATE" admin 8081 hello-from-gate
fly sprites services list -o "$ORG" "$LLM" || true
fly sprites services list -o "$ORG" "$GATE" || true

say "gate -> llm echo, before any grant (expect refused)"
call "$GATE" echo "$LLM"

say "create grant gate-to-llm"
fly sprites grants create -o "$ORG" gate-to-llm --service echo --source-label gate --target-label llm \
  --description "Day 1 spike: the gate may call the llm Sprite's echo service"

say "gate -> llm echo, with the grant (expect hello-from-llm)"
timed "granted call" call "$GATE" echo "$LLM"

say "llm -> gate admin, no grant (expect refused)"
call "$LLM" admin "$GATE"

say "gate without its label -> llm echo (expect refused)"
fly sprites labels remove -o "$ORG" gate "$GATE"
call "$GATE" echo "$LLM"
fly sprites labels add -o "$ORG" gate "$GATE"

say "gate with its label back -> llm echo (expect hello-from-llm)"
call "$GATE" echo "$LLM"
echo "RESULT spike 4: compare the four calls above with their expectations"
