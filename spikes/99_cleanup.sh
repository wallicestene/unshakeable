#!/usr/bin/env bash
# Remove everything the spikes made: the grant, any forks, and the two spike Sprites.
source "$(dirname "$0")/lib.sh"
log 99_cleanup

fly sprites grants delete -o "$ORG" gate-to-llm --service echo --yes 2>&1 || true
for s in "$LLM-f1" "$LLM-f2" "$LLM" "$GATE"; do
  if sprite_exists "$s"; then
    fly sprites destroy -o "$ORG" "$s" --yes --wait
  fi
done
fly sprites list -o "$ORG"
