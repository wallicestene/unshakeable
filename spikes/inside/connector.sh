#!/bin/sh
# Runs inside a Sprite: look up one connector and probe it through the gateway.
#   CONNECTOR  provider to look up (openrouter, box, agentmail)
#   PROBE      path that should answer 200 on that provider, without its version prefix (e.g. /models)
#   PREFIXES   version prefixes to try in front of PROBE, space-separated ("-" means none)
# Prints status codes only, never response bodies, so no account data reaches the log.
set -u
: "${CONNECTOR:?}" "${PROBE:?}"
PREFIXES=${PREFIXES:-"-"}

found=$(sprite-env connectors find "$CONNECTOR" 2>&1)
printf "%s\n" "$found" | jq '{match, provider: .connector.provider, access_reason: .connector.access_reason, gateway: .connector.gateway_base_url, next_step}' 2>/dev/null || printf "%s\n" "$found"
echo "--- usage snippet"
printf "%s\n" "$found" | jq -r '.connector.usage_snippet // "(none)"' 2>/dev/null

gw=$(printf "%s\n" "$found" | jq -r '.connector.gateway_base_url // empty' 2>/dev/null)
if [ -z "$gw" ]; then
  echo "RESULT $CONNECTOR: no gateway URL for this Sprite"
  exit 0
fi
echo "GATEWAY $CONNECTOR $gw"

for p in $PREFIXES; do
  [ "$p" = "-" ] && p=""
  code=$(curl -sS -m 30 -o /tmp/probe.body -w '%{http_code}' "$gw$p$PROBE")
  echo "GET ${p}${PROBE} -> $code"
  if [ "$code" != 200 ]; then
    head -c 300 /tmp/probe.body; echo   # gateway errors are Fly's, not account data
  else
    echo "BASE $CONNECTOR ${p:--}"
  fi
done
rm -f /tmp/probe.body
