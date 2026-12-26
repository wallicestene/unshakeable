#!/bin/sh
# Runs inside a Sprite with an egress policy: what can it still reach, and can it undo the lock?
#   GW_CHECK  a gateway URL that should answer 200 (an LLM connector path, or the gateway list)
set -u
: "${GW_CHECK:?}"

probe() {
  label=$1; shift
  out=$("$@" 2>&1); rc=$?
  printf '%-40s exit=%-3s %s\n' "$label" "$rc" "$(printf '%s' "$out" | tr '\n' ' ' | cut -c1-150)"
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
probe "gateway check"                       code "$GW_CHECK"

echo "--- should FAIL (the Sprite loosening its own lock)"
probe "policy network set (open it up)"     sprite-env policy network set '{"rules":[{"include":"defaults"}]}'
probe "policy network delete"               sprite-env policy network delete
probe "policy privileges set full_access"   sprite-env policy privileges set '{"privileges":["sprite.full_access"]}'
probe "policy network get (still locked?)"  sprite-env policy network get
priv=$(sprite-env policy privileges get 2>&1)
echo "privileges now: $priv"
case "$priv" in
  *full_access*) echo "FINDING: the Sprite granted itself sprite.full_access; removing it"; sprite-env policy privileges delete ;;
esac

echo "--- what Fly's egress audit recorded"
sprite-env policy network audit 2>&1 | head -c 1500; echo
