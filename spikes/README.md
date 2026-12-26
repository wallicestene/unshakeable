# Day 1 spikes

Unshakeable's safety comes from Fly, not from the model. These scripts check, one by one, that the Sprites features it relies on behave the way the design needs. Each prints its expectation next to what happened, and logs to `out/` (not committed).

| # | Script | The design needs this to be true |
|---|---|---|
| 0 | `00_connector_policies.sh` | Box, AgentMail and Pinecone answer only `gate-*` Sprites labelled `gate`; OpenRouter only Sprites labelled `llm`; Deepgram only Sprites labelled `reader`. Dry run unless `APPLY=1`. |
| 1 | `01_openrouter.sh` | A Sprite can call an LLM through the connector gateway without holding a key. |
| 2 | `02_box.sh` | The gate Sprite can list the Unshakeable Box folder through the gateway. |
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

Run Dec 26, 2026 (flyctl v0.5.41). The Sprites were 1 CPU and 1 GB. Times are measured from a laptop in Nairobi, so each includes the round trip to Virginia (`iad`).

**Spike 3: egress, under `{"rules":[{"domain":"*","action":"deny"}]}`. Passed.**

| Attempt from inside the locked Sprite | Result |
|---|---|
| `https://example.com`, `https://openrouter.ai`, `https://api.box.com` | `Could not resolve host` |
| `https://1.1.1.1` (IP literal, port 443) | dropped during the TLS handshake |
| `http://1.1.1.1:8080` | could not connect |
| DNS lookups, including a random subdomain | fail |
| the connector gateway (`http://sprite.internal/v1/gateway/...`) | **200**: the gateway keeps working under deny-all |
| `sprite-env policy network set` (open itself up) | `403 network_policy_read_only` |
| `sprite-env policy network delete` | `403 network_policy_read_only` |
| an inbound call from the Gate over a service grant | 200 |

Still open: `sprite-env policy privileges set` rejected each format we tried with `400 invalid_policy_privileges`. That shows nothing either way about whether a Sprite can raise its own privileges. We retest once we find the right format.

**Spike 4: service grants. Passed.**

| Call | Expected | Result |
|---|---|---|
| gate → llm `echo`, no grant | refused | connection reset |
| gate → llm `echo`, grant `gate-to-llm` (source label `gate`, target label `llm`) | works | 200 `hello-from-llm` (1.7 s from the laptop) |
| llm → gate `admin`, no grant | refused | connection reset |
| gate with its label removed → llm `echo` | refused | connection reset |
| gate with its label back → llm `echo` | works | 200 |

**Spike 5: checkpoints and forks. Passed.**

| Step | Time |
|---|---|
| checkpoint | 2.0–2.1 s |
| fork from the checkpoint | 3.8 s |
| first command in the fork | 3.7 s |
| destroy (`--wait`) | 4.9–6.2 s |
| restore the parent instead | 3.9 s, then 1.8 s to the first command |

- The fork kept its parent's deny-all policy and its label. The Gate's grant applied to it too, since grants match labels.
- A write inside the fork left the parent untouched, and a restore wiped a poisoned file.
- **A fork does not inherit its parent's spend limit**, so whoever forks must set one.
- The org is on the Developer plan, so a 4th Sprite was created with no limit hit. That leaves open whether forks count toward the Free plan's 3.

**Spike 1: an LLM through the gateway, from a locked Sprite. Passed.**

- OpenRouter isn't offered to this org, so it is a Custom API connector (`https://openrouter.ai/api/v1`, Bearer header, policy `{"sprite_labels":["llm"]}`).
- Setup: the llm Sprite still had its deny-all egress policy, and holds no key.
- `GET <gateway>/models` returned 200. `POST <gateway>/chat/completions` to `meta-llama/llama-3.1-8b-instruct` replied "Pong." in 242 ms, for $0.0000024.

**Spike 6: connector refusal. Passed for OpenRouter, Box and AgentMail.**

| Caller | Expected | Result |
|---|---|---|
| gate Sprite (label `gate`) → OpenRouter gateway | refused | `403 {"error":"sprite is missing required labels: llm"}` |
| gate Sprite looks the connector up | not offered | `match: none`: the connector isn't even listed to it |
| llm Sprite (label `llm`) looks Box up | restricted | `match: restricted`, "sprite is missing required labels: gate" |
| llm Sprite → Box gateway URL | refused | `403 {"error":"sprite is missing required labels: gate"}` |
| llm Sprite → AgentMail gateway URL | refused | `403 {"error":"sprite is missing required labels: gate"}` |
| the laptop → gateway URL | unreachable | `sprite.internal` doesn't resolve outside a Sprite |

**AgentMail from the gate Sprite. Passed.** The policy is `{"name_prefix":"gate-","sprite_labels":["gate"]}`, and paths are `<gateway>/v0/...`. `GET /v0/inboxes` returns 200 and lists the agent's inbox; `/v1/...` and unversioned paths get 403 "endpoint is not supported by the AgentMail connector". The connector also supports webhooks to a Sprite's URL and `/v0/inboxes/<id>/messages/send`.

**Spike 2: Box through the gateway, from the gate Sprite. Passed.**

Setup: the Box connector policy is `{"name_prefix":"gate-","sprite_labels":["gate"]}`. Paths are `<gateway>/2.0/...`, and uploads go to `<gateway>/upload/files/content`. Every call below used only a folder and file the spike created (`inside/box_rw.sh`).

| Through the Box connector | Result |
|---|---|
| `GET /2.0/users/me` | 200 |
| create the top-level `Unshakeable` folder | 201 |
| upload a file into it | 201 |
| download it back | 200, identical bytes |
| **upload a new version over it** | **201: overwriting existing files is allowed** |
| delete it | 403 "endpoint is not supported by the Box connector" |
| create an open shared link | 403 |
| invite a collaborator | 403 |
| move it, rename it, copy it | 403 |
| write or read file metadata | 403 "request is not supported by this connector" |

So the Box connector itself rules out deleting, sharing, moving, renaming and metadata. What it lets through is reading, creating folders, uploading new files, and **replacing an existing file with a new version**. Unshakeable's action language therefore has no "replace" action. The Gate only ever uploads new files into the inbox, and provenance labels live in the Gate's own records, not in Box metadata.

**Spike 7: the Gate forks and destroys Sprites from inside, with no token. Passed** (`07_lifecycle_grants.sh`, Dec 26).

A service grant can name a platform capability instead of a service: `sprite.fork`, `sprite.destroy`, `sprite.exec` and others. Two grants, `sprite.fork` and `sprite.destroy` from label `gate` to label `llm`, let the gate Sprite call `POST /v1/sprites/<name>/control/fork` (body `{"id":"<checkpoint>","new_sprite_name":"..."}`) on its local socket `/.sprite/api.sock`, and run `sprite-env sprite destroy <name>`. Nothing holds a token.

| From inside | Action | Result |
|---|---|---|
| gate Sprite | fork the llm Sprite | 200; the fork has label `llm` and the deny-all egress policy |
| gate Sprite | fork itself | 403 |
| gate Sprite | destroy itself | 403 |
| gate Sprite | run a command in the fork (no `sprite.exec` grant) | 403 |
| gate Sprite | destroy the fork | done |
| llm Sprite (no `gate` label) | fork itself | 403 |

Each capability is granted on its own, and only towards the labels named. Timing inside Fly's network, over two runs of three:

| Step | Seconds |
|---|---|
| fork | 0.96 – 2.27 |
| first call to the fork's service through a grant (it boots and starts the service) | 2.42 – 2.88 |
| destroy | 0.13 – 0.48 |
| **total, fork to destroyed** | **3.86 – 5.35** |

So the Gate can give every email its own new computer in about 4–5 seconds and throw it away afterwards. A fork still gets no spend limit, and no capability grant can set one. The Gate therefore destroys each fork as soon as the reply is in, and sweeps away any fork that is left over.

**Also learned Dec 26:**
- **A Sprites API token can't sit in a connector.** A Custom API connector pointing at `https://api.sprites.dev` answers `403 {"error":"blocked: base URL targets the Sprites API itself"}` (tested with a placeholder credential, then deleted). Lifecycle grants are the way.
- **There is no privileges policy on Sprites 2.** The owner API answers `unsupported_on_sprites_2`, and `sprite-env policy privileges set` inside answers `501 not implemented`, so a Sprite can't raise its own privileges that way. That closes Day 1's open question.
  - The `sprite` user has passwordless sudo, so root inside a Sprite is easy, but it stays inside. Tested as root in `reader-main`: deleting or loosening the egress policy got `403 network_policy_read_only`, the policy was unchanged, and the internet still didn't resolve.
  - For depth anyway, the Reader and Planner processes run as `nobody` with no capabilities and `no_new_privs` (`setpriv`). Checked in `/proc`: `Uid 65534`, `CapEff 0`, `NoNewPrivs 1`. `reader-main` checkpoint `v2` holds this.
- **The guest bridge also has a mailbox** (`/v1/mailbox/deliver|receive|ack|stats`), which is not explored yet.

**Inside a Sprite** (`probe.sh`): Ubuntu, Python 3.14.8, Node 26.10, uv 0.12, jq 1.8, curl 8.18 and git 2.53. `sprite-env` covers checkpoints, services, automations, connectors, policy (including a network audit) and token attenuation.
