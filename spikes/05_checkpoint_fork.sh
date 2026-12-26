#!/usr/bin/env bash
# Spike 5: checkpoint, fork, use and destroy, timing each step.
# Also: does a fork keep its parent's egress policy and labels, does a write in a fork
# leave the parent alone, and do forks count against the plan's Sprite limit?
source "$(dirname "$0")/lib.sh"
log 05_checkpoint_fork
F1="$LLM-f1"
F2="$LLM-f2"

say "mark the parent"
sx "$LLM" 'echo clean > "$HOME/marker" && cat "$HOME/marker"'

say "checkpoint the parent"
t0=$(now)
cp_json=$(fly sprites checkpoint create -o "$ORG" -s "$LLM" --comment "spike 5" --json)
t1=$(now)
echo "$cp_json"
python3 -c 'import sys; print(f"TIME checkpoint: {float(sys.argv[2]) - float(sys.argv[1]):.2f}s")' "$t0" "$t1"
cp_id=$(echo "$cp_json" | jq -r '.id // .checkpoint.id // .version_id // empty' 2>/dev/null | tail -1)
if [ -z "$cp_id" ]; then
  cp_id=$(fly sprites checkpoint list -o "$ORG" -s "$LLM" --json | jq -r '(.checkpoints // .)[0].id' 2>/dev/null)
fi
echo "checkpoint id: $cp_id"

say "fork $F1 from $cp_id"
timed "fork" fly sprites fork -o "$ORG" "$LLM" --checkpoint "$cp_id" --name "$F1"
timed "first exec in fork (wake)" sx "$F1" 'cat "$HOME/marker"'
timed "second exec in fork" sx "$F1" 'echo poisoned > "$HOME/marker" && cat "$HOME/marker"'

say "the parent is untouched? (expect clean)"
sx "$LLM" 'cat "$HOME/marker"'

say "the fork kept the policy and labels?"
fly sprites network-policy show -o "$ORG" "$F1" || true
fly sprites info -o "$ORG" "$F1" || true

say "do forks count against the Sprite limit? (sprites now: $(fly sprites list -o "$ORG" --json | jq '.sprites | length'))"
if fly sprites fork -o "$ORG" "$LLM" --checkpoint "$cp_id" --name "$F2" 2>&1; then
  echo "second fork created: no limit hit"
  timed "destroy $F2" fly sprites destroy -o "$ORG" "$F2" --yes --wait
else
  echo "second fork refused (see the error above)"
fi

say "destroy the fork"
timed "destroy $F1" fly sprites destroy -o "$ORG" "$F1" --yes --wait

say "the fallback: restore the parent from its checkpoint instead of forking"
sx "$LLM" 'echo poisoned > "$HOME/marker"'
timed "restore" fly sprites restore -o "$ORG" -s "$LLM" --yes "$cp_id"
timed "first exec after restore" sx "$LLM" 'cat "$HOME/marker"'
echo "RESULT spike 5: timings above; marker after restore should read clean"
