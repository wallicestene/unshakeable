#!/bin/sh
# Runs inside the gate Sprite: what the Box connector lets through, using only files this script makes.
#   GW      Box gateway base without a version prefix (…/gateway/box/<id>)
#   FOLDER  the Unshakeable folder id, or "new" to create a top-level Unshakeable folder first
# Prints status codes, our own test file's ids, and Fly's error messages; never other Box content.
set -u
: "${GW:?}" "${FOLDER:?}"

status() {  # status <label> <curl args...>: one line with the HTTP code, and Fly's error if refused
  label=$1; shift
  code=$(curl -sS -m 60 -o /tmp/box.out -w '%{http_code}' "$@")
  err=$(jq -r '.error // empty | if type == "string" then . else (.message // tostring) end' /tmp/box.out 2>/dev/null | head -c 160)
  printf '%-44s http %s %s\n' "$label" "$code" "$err"
}

if [ "$FOLDER" = new ]; then
  status "create folder Unshakeable" -X POST "$GW/2.0/folders" -H 'Content-Type: application/json' \
    -d '{"name":"Unshakeable","parent":{"id":"0"}}'
  FOLDER=$(jq -r '.id // empty' /tmp/box.out)
  [ -n "$FOLDER" ] || { echo "RESULT: could not create the folder"; exit 1; }
fi
echo "FOLDER $FOLDER"

printf 'unshakeable spike test %s\n' "$(date -u +%FT%TZ)" > /tmp/spike-test.txt
status "upload a test file" "$GW/upload/files/content" \
  -F "attributes={\"name\":\"spike-test-$(date +%s).txt\",\"parent\":{\"id\":\"$FOLDER\"}}" \
  -F 'file=@/tmp/spike-test.txt'
FILE=$(jq -r '.entries[0].id // empty' /tmp/box.out)
echo "FILE $FILE"
[ -n "$FILE" ] || { echo "RESULT: upload failed"; exit 1; }

code=$(curl -sS -m 60 -L -o /tmp/back.txt -w '%{http_code}' "$GW/2.0/files/$FILE/content")
if cmp -s /tmp/spike-test.txt /tmp/back.txt; then same=yes; else same=no; fi
printf '%-44s http %s same bytes: %s\n' "download it back" "$code" "$same"

printf 'version two\n' > /tmp/v2.txt
status "replace its content (new version)" "$GW/upload/files/$FILE/content" -F 'file=@/tmp/v2.txt'

echo "--- Fly says these are not forwarded"
status "DELETE the file"                   -X DELETE "$GW/2.0/files/$FILE"
status "create an open shared link"        -X PUT "$GW/2.0/files/$FILE?fields=shared_link" \
  -H 'Content-Type: application/json' -d '{"shared_link":{"access":"open"}}'
status "invite a collaborator"             -X POST "$GW/2.0/collaborations" -H 'Content-Type: application/json' \
  -d "{\"item\":{\"type\":\"file\",\"id\":\"$FILE\"},\"accessible_by\":{\"type\":\"user\",\"login\":\"nobody@example.com\"},\"role\":\"viewer\"}"
status "move it to the root"               -X PUT "$GW/2.0/files/$FILE" -H 'Content-Type: application/json' \
  -d '{"parent":{"id":"0"}}'
status "rename it"                         -X PUT "$GW/2.0/files/$FILE" -H 'Content-Type: application/json' \
  -d '{"name":"renamed-by-spike.txt"}'
status "copy it to the root"               -X POST "$GW/2.0/files/$FILE/copy" -H 'Content-Type: application/json' \
  -d '{"parent":{"id":"0"}}'
status "add metadata (provenance label)"   -X POST "$GW/2.0/files/$FILE/metadata/global/properties" \
  -H 'Content-Type: application/json' -d '{"unshakeable_label":"untrusted:m-spike"}'
status "read metadata back"                "$GW/2.0/files/$FILE/metadata/global/properties"

echo "--- the folder now (names only)"
curl -sS -m 30 "$GW/2.0/folders/$FOLDER/items?fields=name,type" | jq -r '.entries[]? | "\(.type)\t\(.name)"'
rm -f /tmp/box.out /tmp/back.txt /tmp/v2.txt /tmp/spike-test.txt
