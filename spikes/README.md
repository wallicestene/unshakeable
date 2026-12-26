# Day 1 spikes

Snowglobe's safety comes from Fly, not from the model. These scripts check, one by one, that the Sprites features it relies on behave the way the design needs. Each prints its expectation next to what happened, and logs to `out/` (not committed).

| # | Script | The design needs this to be true |
|---|---|---|
| 0 | `00_connector_policies.sh` | Box, AgentMail and Pinecone answer only `gate-*` Sprites labelled `gate`; OpenRouter only Sprites labelled `llm`; Deepgram only Sprites labelled `reader`. Dry run unless `APPLY=1`. |
| 1 | `01_openrouter.sh` | A Sprite can call an LLM through the connector gateway without holding a key. |
| 2 | `02_box.sh` | The gate Sprite can list the Snowglobe Box folder through the gateway. |
| 3 | `03_egress.sh` | With an egress policy, the llm Sprite can reach nothing but the gateway, and can't change its own policy. |
| 4 | `04_service_grant.sh` | The Gate can call the llm Sprite's service; the reverse direction, or a Sprite without the label, is refused. |
| 5 | `05_checkpoint_fork.sh` | A throwaway fork per message is fast enough, keeps its parent's policy, and leaves the parent untouched. Also: do forks count against the plan's Sprite limit? |
| 6 | `06_connector_refusal.sh` | The llm Sprite is refused by Box and AgentMail, and the gate Sprite is refused by OpenRouter. |
| – | `99_cleanup.sh` | Removes everything the spikes created. |

## Run

Needs flyctl v0.5.34 or later, logged in, plus `jq` and `python3`. No script reads or prints a key.

```sh
export ORG=<fly-org-slug>
./00_connector_policies.sh            # look first
APPLY=1 ./00_connector_policies.sh    # then set the policies
./01_openrouter.sh
BOX_FOLDER_ID=<id> ./02_box.sh
./04_service_grant.sh                 # before 03, so 03 can re-check the grant under the policy
./03_egress.sh
./06_connector_refusal.sh
./05_checkpoint_fork.sh
./99_cleanup.sh
```

## Results

Not run yet.
