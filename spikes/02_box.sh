#!/usr/bin/env bash
# Spike 2: list the Unshakeable Box folder through the gateway, from the gate Sprite.
#   BOX_FOLDER_ID  the folder's id, from its app.box.com/folder/<id> URL. Without it, the
#                  script finds the top-level folder named exactly "Unshakeable".
source "$(dirname "$0")/lib.sh"
log 02_box

say "create $GATE (label gate)"
ensure_sprite "$GATE" gate

say "Box connector, seen from $GATE"
out=$(run_inside "$GATE" connector.sh CONNECTOR=box PROBE=/users/me PREFIXES="/2.0 -")
echo "$out"
gw=$(echo "$out" | awk '$1=="GATEWAY"{print $3}')
base=$(echo "$out" | awk '$1=="BASE"{print $3; exit}')
if [ -z "$gw" ] || [ -z "$base" ]; then
  echo "RESULT spike 2: FAILED, no working Box path through the gateway"; exit 1
fi
[ "$base" = "-" ] && base=""
echo "$gw$base" > "$LOG_DIR/box.gw"

if [ -z "${BOX_FOLDER_ID:-}" ]; then
  say "find the Unshakeable folder"
  found=$(run_inside "$GATE" box_find.sh GW="$gw$base")
  echo "$found"
  BOX_FOLDER_ID=$(echo "$found" | awk '$1=="FOLDER"{print $2}')
  [ -n "$BOX_FOLDER_ID" ] || { echo "RESULT spike 2: FAILED, create a top-level folder named Unshakeable"; exit 1; }
fi
echo "$BOX_FOLDER_ID" > "$LOG_DIR/box.folder"

say "list the Unshakeable folder ($BOX_FOLDER_ID)"
run_inside "$GATE" box_list.sh GW="$gw$base" FOLDER_ID="$BOX_FOLDER_ID"

say "AgentMail connector, seen from $GATE (lookup only)"
run_inside "$GATE" connector.sh CONNECTOR=agentmail PROBE=/inboxes PREFIXES="/v0 /v1 -"
echo "RESULT spike 2: see the listing above; Box gateway base saved to $LOG_DIR/box.gw"
