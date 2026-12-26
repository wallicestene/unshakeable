#!/bin/sh
# Runs inside the gate Sprite: find the top-level folder named exactly "Unshakeable".
# Prints only that folder's id; nothing else in the account reaches the log.
#   GW  Box gateway base, including any version prefix (from connector.sh)
set -u
: "${GW:?}"
resp=$(curl -sS -m 30 "$GW/folders/0/items?fields=id,name,type&limit=1000")
id=$(printf "%s\n" "$resp" | jq -r '[.entries[]? | select(.type == "folder" and .name == "Unshakeable") | .id][0] // empty' 2>/dev/null)
if [ -n "$id" ]; then
  echo "FOLDER $id"
else
  echo "no top-level folder named Unshakeable (http body hidden)"
fi
