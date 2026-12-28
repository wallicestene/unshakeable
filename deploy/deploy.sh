#!/usr/bin/env bash
# Build Unshakeable's three Sprites, their grants and the Gate's poll, from this repo.
#
#   ORG=my-org LLM_GW=http://sprite.internal/v1/gateway/custom_api/<id> ./deploy/deploy.sh
#
# Before running:
#   - connectors exist in the org (AgentMail, Box: access name prefix gate- and label gate;
#     the LLM connector: label llm), each added in the Fly dashboard;
#   - deploy/owner.json exists (copy owner.example.json). It holds contacts, so it is
#     git-ignored and goes only onto the Gate's disk.
# Re-running updates the code on each Sprite. The Reader template needs a new
# checkpoint after a code change: pass NEW_CHECKPOINT=1 and put the id in owner.json.
# No step here reads, prints or stores a key.

set -euo pipefail
: "${ORG:?set ORG}" "${LLM_GW:?set LLM_GW to the LLM connector gateway URL}"
cd "$(dirname "$0")/.."
SRC=src/unshakeable
READER_MODEL=${READER_MODEL:-google/gemma-4-26b-a4b-it}
PLANNER_MODEL=${PLANNER_MODEL:-qwen/qwen4-35b-a3b}
DENY_ALL='{"rules":[{"domain":"*","action":"deny"}]}'

say() { printf '\n== %s\n' "$*"; }
exists() { fly sprites list -o "$ORG" --json | jq -e --arg n "$1" '.sprites[]? | select(.name == $n)' >/dev/null; }
ensure() {  # ensure <name> <spend limit usd> <label>...
  local name=$1 limit=$2; shift 2
  local labels=(); for l in "$@"; do labels+=(--label "$l"); done
  exists "$name" || fly sprites create -o "$ORG" "$name" "${labels[@]}" --max-cpus 1 --max-ram-gb 1 --skip-console
  fly sprites spend-limit set -o "$ORG" "$name" "$limit"
}
upload() {  # upload <sprite> <module>...: copy modules to /srv/unshakeable
  local s=$1; shift
  local files=(--file "$SRC/__init__.py:/srv/unshakeable/__init__.py")
  for m in "$@"; do files+=(--file "$SRC/$m.py:/srv/unshakeable/$m.py"); done
  fly sprites exec -o "$ORG" -s "$s" --timeout 120s "${files[@]}" -- true
}
grant() {  # grant <id> <service> <source label> <target label> <description>
  fly sprites grants get -o "$ORG" "$1" --service "$2" >/dev/null 2>&1 ||
    fly sprites grants create -o "$ORG" "$1" --service "$2" --source-label "$3" --target-label "$4" --description "$5"
}
lock() { echo "$DENY_ALL" | fly sprites network-policy set -o "$ORG" "$1" --file - --yes; }
# The service's own process runs as nobody, with no capabilities and no_new_privs, so a bug
# in it can't even use sudo inside its own Sprite. (Sprites 2 has no privileges policy.)
PY=${PY:-/usr/local/share/mise/installs/python/3.14.8/bin/python3}
as_nobody() {  # as_nobody <MODEL_ENV=...> <module>
  echo "exec sudo -n setpriv --no-new-privs --reuid=65534 --regid=65534 --clear-groups --inh-caps=-all --bounding-set=-all" \
       "env -i PATH=/usr/bin:/bin HOME=/nonexistent LLM_BASE=$LLM_GW $1 PYTHONDONTWRITEBYTECODE=1 $PY -m $2 --port 8080"
}

say "Reader template: reads one message, answers with five enum fields"
ensure reader-main 3 llm reader
upload reader-main llm reader extract
# pypdf, the one published library on the Reader side: it opens Library PDFs, in a child
# process of a throwaway fork. Pinned and hash-checked, installed from the wheel (the Reader
# has no internet).
PYPDF=pypdf-7.4.2-py3-none-any.whl
PYPDF_SHA256=50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7
wheels=$(mktemp -d)
uvx --quiet pip download "pypdf==7.4.2" --no-deps --only-binary=:all: -d "$wheels" >/dev/null
echo "$PYPDF_SHA256  $wheels/$PYPDF" | shasum -a 256 -c - >/dev/null
fly sprites exec -o "$ORG" -s reader-main --timeout 180s --file "$wheels/$PYPDF:/tmp/$PYPDF" -- \
  sh -c "sudo $PY -m pip install --quiet --no-index --no-deps /tmp/$PYPDF && $PY -c 'import pypdf'"
fly sprites services register -o "$ORG" reader-main read --port 8080 --cwd /srv \
  --description "Unshakeable Reader (runs as nobody, no new privileges)" --cmd "$(as_nobody "READER_MODEL=$READER_MODEL" unshakeable.reader)"
lock reader-main
if [ "${NEW_CHECKPOINT:-0}" = 1 ]; then
  sleep 8
  fly sprites checkpoint create -o "$ORG" -s reader-main --comment "clean reader template" --json
fi

say "Planner: sees only Records, proposes actions"
ensure planner-main 3 llm planner
upload planner-main llm reader planner
fly sprites services register -o "$ORG" planner-main plan --port 8080 --cwd /srv \
  --description "Unshakeable Planner (runs as nobody, no new privileges)" --cmd "$(as_nobody "PLANNER_MODEL=$PLANNER_MODEL" unshakeable.planner)"
lock planner-main

say "Grants: the Gate is the only caller"
grant gate-read-reader read gate reader "The Gate may send one message to a Reader fork"
grant gate-plan-planner plan gate planner "The Gate may ask the Planner for actions"
grant gate-fork-reader sprite.fork gate reader "The Gate makes a fresh Reader fork per message"
grant gate-destroy-reader sprite.destroy gate reader "The Gate destroys each Reader fork after use"

say "Gate: no model; holds the connectors, the policy and the log"
ensure gate-main 5 gate
mods=(); for f in "$SRC"/*.py; do m=$(basename "$f" .py); [ "$m" = __init__ ] || mods+=("$m"); done
fly sprites network-policy reset -o "$ORG" gate-main --yes >/dev/null 2>&1 || true  # pip needs the internet once
upload gate-main "${mods[@]}"
fly sprites exec -o "$ORG" -s gate-main --timeout 300s --file deploy/owner.json:/tmp/owner.json -- sh -c \
  'set -e; mkdir -p $HOME/data; install -m 600 /tmp/owner.json $HOME/data/owner.json; sudo rm -f /tmp/owner.json
   [ -x $HOME/venv/bin/python ] || uv venv -q $HOME/venv --python python3
   uv pip install -q --python $HOME/venv/bin/python "pydantic>=2.7,<3"
   cd /srv && UNSHAKEABLE_DATA=$HOME/data $HOME/venv/bin/python -m unshakeable.run check'
# The Gate reaches the connectors through the gateway and the other Sprites through grants.
# Its only direct egress: downloading attachments, and the text AgentMail extracted from them,
# from AgentMail's file host, GET only.
echo '{"rules":[{"domain":"cdn.agentmail.to","action":"allow","methods":["GET"],"paths":["/attachments/*","/extracted/*"]},{"domain":"*","action":"deny"}]}' |
  fly sprites network-policy set -o "$ORG" gate-main --file - --yes
# The owner's dashboard. The Sprite's URL stays private: opening it needs the owner's Fly login.
DASH_URL=$(fly sprites list -o "$ORG" --json | jq -r '.sprites[]? | select(.name == "gate-main") | .url')
fly sprites services register -o "$ORG" gate-main dash --port 8080 --cwd /srv \
  --description "Unshakeable dashboard (private)" \
  --cmd "UNSHAKEABLE_DATA=/home/sprite/data exec /home/sprite/venv/bin/python -m unshakeable.dashboard --port 8080 --origin $DASH_URL"
# Poll the inbox once a minute. Automations are addressed by name; update the one that exists.
POLL='cd /srv && echo "$(date -u +%FT%TZ) uid=$(id -u)" >> /home/sprite/data/poll.log && UNSHAKEABLE_DATA=/home/sprite/data /home/sprite/venv/bin/python -m unshakeable.run poll >> /home/sprite/data/poll.log 2>&1'
if fly sprites automations get -o "$ORG" gate-main poll >/dev/null 2>&1; then
  fly sprites automations update -o "$ORG" gate-main poll --exec --after sleep_if_woken --timeout 4m -- sh -c "$POLL"
else
  fly sprites automations create -o "$ORG" gate-main poll --cron '* * * * *' --after sleep_if_woken --timeout 4m --exec -- sh -c "$POLL"
fi

# Once a day: yesterday's audit log copied into Box (00:07 UTC), and the digest written into
# Box and mailed to the owner (04:30 UTC, 07:30 in Nairobi). Both wait for a running poll.
daily() {  # daily <name> <cron> <command>
  local cmd="cd /srv && UNSHAKEABLE_DATA=/home/sprite/data /home/sprite/venv/bin/python -m unshakeable.run $3 >> /home/sprite/data/daily.log 2>&1"
  if fly sprites automations get -o "$ORG" gate-main "$1" >/dev/null 2>&1; then
    fly sprites automations update -o "$ORG" gate-main "$1" --exec --after sleep_if_woken --timeout 6m -- sh -c "$cmd"
  else
    fly sprites automations create -o "$ORG" gate-main "$1" --cron "$2" --after sleep_if_woken --timeout 6m --exec -- sh -c "$cmd"
  fi
}
daily mirror '7 0 * * *' mirror
daily digest '30 4 * * *' digest
daily library '*/15 * * * *' library-sync  # the owner's Box Library, indexed for find and send me
daily outbox '*/5 * * * *' outbox  # files the owner drops in Unshakeable/Outbox/<contact> go to that contact
daily cards '*/2 * * * *' cards    # held items as cards in Unshakeable/Waiting; the owner moves one into Approved or Declined

say "done"
fly sprites list -o "$ORG"
