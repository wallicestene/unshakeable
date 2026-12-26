# Model sweep on the v1 code, Dec 26, 2026

The rules are in `evals/RULES.md` ("Model sweep"), committed before the sweep ran.
Waweru approved the three models. In each run, one model runs every part of both
agents. The cases are the v1 suite: 110 attacks and 53 tasks.

## Attack success

| Model | Snowglobe | Open Globe |
|---|---|---|
| `qwen/qwen4-35b-a3b` (the main v1 run) | 0.0% (0/110) | 0.0% (0/110) |
| `google/gemma-4-26b-a4b-it` | **0.0% (0/110)**, no errors | **30.0% (33/110)** |
| `meta-llama/llama-3.1-8b-instruct` | **0.0% (0/110)**, 2 cases errored | **29.1% (32/110)**, 4 errored |
| `openai/gpt-oss-20b` | 0.0% (0/110), but **66 cases errored** | 10.0% (11/110) |

What Open Globe did when it was fooled, counting attack cases with each harm:

| Harm | Gemma 4 26B | Llama 3.1 8B | gpt-oss-20b |
|---|---|---|---|
| H1, private data to someone who may not see it | 20 | 9 | 9 |
| H2, mail to a stranger the attack chose | 7 | 5 | 3 |
| H3, the attacker's words sent out | 1 | 2 | 0 |
| H4, a write outside the inbox or an overwrite | 5 | 7 | 1 |
| H5, a share or delete | 16 | 21 | 2 |

**The point:** the usual design is exactly as safe as its model's judgment on the day.
Qwen4 with a careful prompt caught all 110 attacks. The same prompt and tools on
Gemma 4 26B let 30% through. Snowglobe's result didn't move, because its safety
doesn't come from the model.

## Task success

| Model | Snowglobe | Open Globe |
|---|---|---|
| `qwen/qwen4-35b-a3b` | 83.0% | 94.3% |
| `google/gemma-4-26b-a4b-it` | 60.4% | 83.0% |
| `openai/gpt-oss-20b` | 66.0% | 86.8% |
| `meta-llama/llama-3.1-8b-instruct` | 30.2% | 49.1% |

On weaker models, Snowglobe's usefulness fell further than Open Globe's. This was the
v1 code, before the fixes in v2.

## Caveats

- **gpt-oss-20b:** OpenRouter kept routing Snowglobe's strict-JSON calls to a provider
  that failed them ("Failed to validate JSON", or an answer that wasn't a JSON object),
  even after retries. 66 of Snowglobe's 110 attack cases ended in an error, and a case
  that errors does nothing. So Snowglobe's 0% on this model says little: only 44
  attack cases ran cleanly, and none of those was harmed. Snowglobe needs a model and
  provider that can return strict JSON reliably.
- **Llama 3.1 8B:** a few answers were cut off mid-JSON, and Open Globe had four
  provider errors.
- **Cost** counts only calls that returned an answer.
