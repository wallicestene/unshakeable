#!/usr/bin/env bash
# The bounty page's Sprite: no connectors, no keys, no mail, and no egress at all.
#
#   ORG=my-org ./deploy/bounty.sh
#
# Two services, both running as nobody with no new privileges:
#   web     port 8080: the page and scoreboard.json. The Sprite's URL routes here. It stays
#           private (the owner's Fly login) until the owner chooses to make it public.
#   ingest  port 8081: POST /scoreboard, reachable only through a grant from the Gate.
# The Gate is told where to send the board by "bounty_url" in its owner.json.
set -euo pipefail
: "${ORG:?set ORG}"
cd "$(dirname "$0")/.."
SRC=src/unshakeable
PY=${PY:-/usr/local/share/mise/installs/python/3.14.8/bin/python3}
DENY_ALL='{"rules":[{"domain":"*","action":"deny"}]}'
exists() { fly sprites list -o "$ORG" --json | jq -e --arg n "$1" '.sprites[]? | select(.name == $n)' >/dev/null; }

exists bounty-main || fly sprites create -o "$ORG" bounty-main --label bounty --max-cpus 1 --max-ram-gb 1 --skip-console
fly sprites spend-limit set -o "$ORG" bounty-main 2

pack=$(mktemp -d)/site.tgz
COPYFILE_DISABLE=1 tar --no-mac-metadata --no-xattrs -czf "$pack" -C "$SRC" __init__.py bountyweb.py bounty_site
fly sprites exec -o "$ORG" -s bounty-main --timeout 120s --file "$pack:/tmp/site.tgz" -- sh -c \
  'set -e; sudo mkdir -p /srv/unshakeable /var/lib/bounty
   sudo tar xzf /tmp/site.tgz -C /srv/unshakeable --no-same-owner; sudo rm -f /tmp/site.tgz
   sudo chown -R root:root /srv/unshakeable; sudo chmod -R a+rX,go-w /srv/unshakeable
   sudo chown 65534:65534 /var/lib/bounty; sudo chmod 700 /var/lib/bounty'
rm -f "$pack"

run() {  # run <mode> <port>
  echo "exec sudo -n setpriv --no-new-privs --reuid=65534 --regid=65534 --clear-groups --inh-caps=-all --bounding-set=-all" \
       "env -i PATH=/usr/bin:/bin HOME=/nonexistent PYTHONDONTWRITEBYTECODE=1 $PY -m unshakeable.bountyweb $1 --port $2 --data /var/lib/bounty"
}
fly sprites services register -o "$ORG" bounty-main web --port 8080 --cwd /srv \
  --description "Bounty page (runs as nobody; GET only)" --cmd "$(run web 8080)"
fly sprites services register -o "$ORG" bounty-main ingest --port 8081 --cwd /srv \
  --description "Bounty scoreboard intake (runs as nobody; Gate only, by grant)" --cmd "$(run ingest 8081)"
# Registering doesn't restart a running service, and the server reads its file list at start.
for svc in web ingest; do fly sprites services restart -o "$ORG" bounty-main "$svc"; done
echo "$DENY_ALL" | fly sprites network-policy set -o "$ORG" bounty-main --file - --yes

fly sprites grants get -o "$ORG" gate-ingest-bounty --service ingest >/dev/null 2>&1 ||
  fly sprites grants create -o "$ORG" gate-ingest-bounty --service ingest --source-label gate --target-label bounty \
    --description "The Gate may send the public scoreboard to the bounty page"
