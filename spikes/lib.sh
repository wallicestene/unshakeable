# Shared helpers for the Day 1 spikes. Source this from a spike script.
# Needs flyctl v0.5.34 or later, logged in (`fly auth login`), plus jq and python3.
# No script here reads, prints or stores a key: `fly sprites api` adds the login token itself.

set -euo pipefail

: "${ORG:?set ORG to the Fly organization slug}"
SPIKES_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
LOG_DIR=${LOG_DIR:-$SPIKES_DIR/out}
mkdir -p "$LOG_DIR"

GATE=${GATE:-gate-spike}  # stands in for the Gate: may use Box and AgentMail, no LLM
LLM=${LLM:-llm-spike}     # stands in for the Reader and Planner: may use the LLM, nothing else

API_VERSION_HEADER="Sprites-Api-Version: 2026-12-01"

say() { printf '\n== %s\n' "$*"; }

now() { python3 -c 'import time; print(f"{time.time():.3f}")'; }

# timed <label> <command...>: run a command and print how long it took.
timed() {
  local label=$1; shift
  local t0 t1 rc=0
  t0=$(now)
  "$@" || rc=$?
  t1=$(now)
  python3 -c 'import sys; print(f"TIME {sys.argv[1]}: {float(sys.argv[3]) - float(sys.argv[2]):.2f}s (exit {sys.argv[4]})")' "$label" "$t0" "$t1" "$rc"
  return 0
}

# api <path> [curl options...]: call the Sprites 2 API with the saved login.
api() {
  local path=$1; shift
  fly sprites api -o "$ORG" "$path" -H "$API_VERSION_HEADER" "$@"
}

# sx <sprite> <shell command>: run a shell command inside a Sprite.
sx() {
  local sprite=$1; shift
  fly sprites exec -o "$ORG" -s "$sprite" --timeout 3m -- sh -c "$*"
}

# run_inside <sprite> <script in spikes/inside/> [KEY=value...]: upload a script and run it.
run_inside() {
  local sprite=$1 script=$2; shift 2
  local envs=()
  local kv
  for kv in "$@"; do envs+=(-e "$kv"); done
  fly sprites exec -o "$ORG" -s "$sprite" --timeout 5m ${envs[@]+"${envs[@]}"} \
    --file "$SPIKES_DIR/inside/$script:/tmp/$script" -- sh "/tmp/$script"
}

sprite_exists() {
  fly sprites list -o "$ORG" --json | jq -e --arg n "$1" '.sprites[]? | select(.name == $n)' >/dev/null
}

# ensure_sprite <name> <label>: create a small Sprite with one label, unless it exists.
ensure_sprite() {
  local name=$1 label=$2
  if sprite_exists "$name"; then
    echo "$name exists"
  else
    timed "create $name" fly sprites create -o "$ORG" "$name" --label "$label" \
      --max-cpus 1 --max-ram-gb 1 --skip-console
    fly sprites spend-limit set -o "$ORG" "$name" "${SPEND_LIMIT_USD:-2}" || echo "WARN: no spend limit on $name"
  fi
}

# log <name>: send the rest of this script's output to the terminal and to out/<name>.log too.
log() {
  local file="$LOG_DIR/$1.log"
  exec > >(tee "$file") 2>&1
  echo "log: $file   date: $(date -u +%Y-%m-%dT%H:%M:%SZ)   flyctl: $(fly version | awk '{print $2}')"
}
