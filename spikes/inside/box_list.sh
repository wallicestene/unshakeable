#!/bin/sh
# Runs inside the gate Sprite: list one Box folder through the gateway (names and types only).
#   GW         Box gateway base, including any version prefix (from connector.sh)
#   FOLDER_ID  the Unshakeable folder's id (the number in its app.box.com/folder/<id> URL)
set -u
: "${GW:?}" "${FOLDER_ID:?}"
resp=$(curl -sS -m 30 "$GW/folders/$FOLDER_ID/items?fields=name,type&limit=50")
printf "%s\n" "$resp" | jq -r '"total_count: \(.total_count // "?")", (.entries[]? | "\(.type)\t\(.name)")' 2>/dev/null ||
  printf "%s\n" "$resp" | head -c 300
