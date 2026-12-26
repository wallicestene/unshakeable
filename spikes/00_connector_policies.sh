#!/usr/bin/env bash
# Spike 0: show the org's connectors and set who may use each one.
#
#   Box, AgentMail, Pinecone -> only Sprites named gate-* that also carry the label "gate"
#   OpenRouter               -> only Sprites with the label "llm" (Reader, Planner, Baseline)
#   Deepgram                 -> only Sprites with the label "reader": it transcribes strangers'
#                               voice notes, and its API can fetch audio from a URL, so no
#                               Sprite holding private data gets it
#
# Dry run by default. APPLY=1 writes the policies.
# Prints connector id, provider and policy only: the API also returns the account name, which stays hidden.
source "$(dirname "$0")/lib.sh"
log 00_connector_policies

policy_for() {
  case "$1" in
    box|agentmail|pinecone) echo '{"name_prefix":"gate-","sprite_labels":["gate"]}' ;;
    openrouter)             echo '{"sprite_labels":["llm"]}' ;;
    deepgram)               echo '{"sprite_labels":["reader"]}' ;;
    *)                      echo '' ;;
  esac
}

say "connectors in $ORG (before)"
conns=$(api /v1/oauth/connections)
echo "$conns" | jq -r '.connections[] | [.id, .provider, (.access_policy | tojson)] | @tsv'

say "planned policies"
# OpenRouter may only be offered as a Custom API connector: call that one "openrouter".
# The match reads provider_info inside jq and prints only the derived name.
echo "$conns" | jq -r '.connections[] |
  [.id, (if .provider == "custom_api" and ((.provider_info // {}) | tostring | test("openrouter"; "i"))
         then "openrouter" else .provider end)] | @tsv' |
while IFS=$'\t' read -r id provider; do
  p=$(policy_for "$provider")
  if [ -z "$p" ]; then
    echo "$provider ($id): not part of Unshakeable, left alone"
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
