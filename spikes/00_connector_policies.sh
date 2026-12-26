#!/usr/bin/env bash
# Spike 0: show the org's connectors and set who may use each one.
#
#   Box, AgentMail -> only Sprites named gate-* that also carry the label "gate"
#   OpenRouter     -> only Sprites with the label "llm"
#
# Dry run by default. APPLY=1 writes the policies.
# Prints connector id, provider and policy only: the API also returns the account name, which stays hidden.
source "$(dirname "$0")/lib.sh"
log 00_connector_policies

policy_for() {
  case "$1" in
    box|agentmail) echo '{"name_prefix":"gate-","sprite_labels":["gate"]}' ;;
    openrouter)    echo '{"sprite_labels":["llm"]}' ;;
    *)             echo '' ;;
  esac
}

say "connectors in $ORG (before)"
conns=$(api /v1/oauth/connections)
echo "$conns" | jq -r '.connections[] | [.id, .provider, (.access_policy | tojson)] | @tsv'

say "planned policies"
echo "$conns" | jq -r '.connections[] | [.id, .provider] | @tsv' |
while IFS=$'\t' read -r id provider; do
  p=$(policy_for "$provider")
  if [ -z "$p" ]; then
    echo "$provider ($id): not part of Snowglobe, left alone"
    continue
  fi
  echo "$provider ($id): $p"
  if [ "${APPLY:-0}" = 1 ]; then
    api "/v1/oauth/connections/$id" -X PUT -H 'Content-Type: application/json' \
      -d "{\"access_policy\":$p}" | jq -c '.connection | {provider, access_policy}'
  fi
done

if [ "${APPLY:-0}" = 1 ]; then
  say "connectors in $ORG (after)"
  api /v1/oauth/connections | jq -r '.connections[] | [.id, .provider, (.access_policy | tojson)] | @tsv'
else
  echo; echo "dry run: run again with APPLY=1 to write these policies"
fi
