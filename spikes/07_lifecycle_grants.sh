#!/usr/bin/env bash
# Spike 7: the Gate forks and destroys Sprites from inside, through lifecycle
# grants (sprite.fork, sprite.destroy), with no token anywhere. Then checks that
# grants are per capability and per label, and from the llm side, that a Sprite
# without the gate label can't fork.
# Run after 04 and 05 (needs the gate and llm Sprites and a checkpoint on llm).
source "$(dirname "$0")/lib.sh"
log 07_lifecycle_grants

CHECKPOINT=${CHECKPOINT:-v1}

say "lifecycle grants: gate may fork and destroy llm Sprites, nothing else"
for cap in fork destroy; do
  if fly sprites grants list -o "$ORG" --json 2>/dev/null | jq -e --arg id "gate-$cap-llm" '.. | objects | select(.id? == $id)' >/dev/null; then
    echo "gate-$cap-llm exists"
  else
    fly sprites grants create -o "$ORG" "gate-$cap-llm" --service "sprite.$cap" \
      --source-label gate --target-label llm --description "Spike 7: the gate may $cap llm Sprites"
  fi
done

say "from inside $GATE"
run_inside "$GATE" lifecycle.sh SOURCE="$LLM" CHECKPOINT="$CHECKPOINT" SELF="$GATE"

say "from inside $LLM (no gate label): fork should be 403"
sx "$LLM" "curl -sS -m 60 --unix-socket /.sprite/api.sock -X POST -H 'Content-Type: application/json' \
  -d '{\"id\":\"$CHECKPOINT\",\"new_sprite_name\":\"llm-fork-should-fail\"}' -o /dev/null -w 'fork -> http %{http_code}\n' \
  http://localhost/v1/sprites/$LLM/control/fork"

say "left behind (should be only the spike Sprites)"
fly sprites list -o "$ORG" --json | jq -r '.sprites[]?.name'
