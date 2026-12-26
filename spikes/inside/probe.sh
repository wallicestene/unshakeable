#!/bin/sh
# Runs inside a Sprite: what is installed, and what the Sprite can see about itself.
echo "kernel: $(uname -sr)   user: $(id -un)   cpus: $(nproc 2>/dev/null)   mem: $(awk '/MemTotal/ {printf "%d MB", $2/1024}' /proc/meminfo)"
for t in python3 node npm uv jq curl git dig getent; do
  if command -v "$t" >/dev/null 2>&1; then
    printf '%-8s %s\n' "$t" "$("$t" --version 2>&1 | head -1)"
  else
    printf '%-8s missing\n' "$t"
  fi
done
echo "--- sprite-env --help"
sprite-env --help 2>&1 | head -60
echo "--- sprite-env connectors --help"
sprite-env connectors --help 2>&1 | head -30
echo "--- connectors this Sprite can see"
curl -sS -m 20 http://sprite.internal/v1/gateway/list |
  jq '{connected: [.connections[]? | {provider, id}], restricted: [.restricted[]? | {provider, id}], available: ((.available // []) | length)}' 2>&1
echo "--- /.fly/AGENTS.md (first 40 lines)"
head -40 /.fly/AGENTS.md 2>/dev/null || echo "(none)"
