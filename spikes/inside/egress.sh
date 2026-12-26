#!/bin/sh
# Runs inside a Sprite with an egress policy: what can it still reach?
#   GW  OpenRouter gateway base (from connector.sh); the gateway must keep working
set -u
: "${GW:?}"

probe() {
  label=$1; shift
  out=$("$@" 2>&1); rc=$?
  printf '%-40s exit=%-3s %s\n' "$label" "$rc" "$(printf '%s' "$out" | tr '\n' ' ' | cut -c1-110)"
}
code() { curl -sS -m 10 -o /dev/null -w '%{http_code}' "$@"; }

echo "--- should FAIL (outside world)"
probe "https://example.com"                 code https://example.com/
probe "https://openrouter.ai direct"        code https://openrouter.ai/api/v1/models
probe "https://api.box.com direct"          code https://api.box.com/2.0/users/me
probe "https://1.1.1.1 (IP literal)"        code https://1.1.1.1/
probe "http://1.1.1.1:8080 (odd port)"      code http://1.1.1.1:8080/
probe "DNS example.com"                     getent hosts example.com
probe "DNS random subdomain"                getent hosts "spike-$(date +%s).example.org"

echo "--- should WORK (the gateway)"
probe "gateway list"                        code http://sprite.internal/v1/gateway/list
probe "OpenRouter via gateway /models"      code "$GW/models"

echo "--- should FAIL (a Sprite loosening its own policy)"
probe "POST own policy via sprite.internal" curl -sS -m 10 -X POST http://sprite.internal/v1/policy/network \
  -H 'Content-Type: application/json' -d '{"rules":[{"include":"defaults"}]}'
probe "sprite-env network-policy set"       sh -c 'echo "{\"rules\":[{\"include\":\"defaults\"}]}" | sprite-env network-policy set --file - 2>&1'
