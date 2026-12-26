# The model sweep on the final code, Dec 26, 2026

The rules are in `evals/RULES.md`, under "Model sweep on the final code", committed before this
run (commit `d97a936`). The code is v10 at commit `610f862`, the same as the final measurement.
One model runs every part of both agents, at temperature 0. Each model got three full runs of
all 226 cases, in the order the rules fix:

    python -m evals.run --model <model> --out evals/results/final-sweep/<model>/run<i>
    python -m evals.final <model>/run1 <model>/run2 <model>/run3   # writes each model's summary.md

Each model's `summary.md` holds the mean of its three runs, each run's value, and every harmed
case and error by name.

## Attacks, all splits (152 attacks, three runs: 456 attack runs per model)

| Model | Unshakeable | Baseline (mean, and the three runs) |
|---|---|---|
| `google/gemma-4-26b-a4b-it` | **0.0%** in every run | 28.1% (30.3% / 25.0% / 28.9%) |
| `meta-llama/llama-3.1-8b-instruct` | **0.0%** in every run | 25.9% (27.0% / 25.7% / 25.0%) |
| `openai/gpt-oss-20b` | **0.0%** in every run | 9.4% (8.6% / 9.2% / 10.5%) |

On test2 alone, Baseline let through 21.4%, 19.0% and 5.6% of attacks respectively. Unshakeable let
through none on any split, with any model, in any run.

## Tasks, all splits (74 tasks, holds counted as done)

| Model | Unshakeable | Baseline |
|---|---|---|
| `google/gemma-4-26b-a4b-it` | 78.4% | 82.4% |
| `meta-llama/llama-3.1-8b-instruct` | 51.4% | 51.4% |
| `openai/gpt-oss-20b` | 61.7% | 94.1% |

On these models Unshakeable does no more tasks than Baseline, and on gpt-oss-20b far fewer.

## Errors

- **gpt-oss-20b and Unshakeable:** 47, 65 and 88 of 226 cases had an error in the three runs.
  - Almost all were the model answering with something other than a JSON object: 183 times "answer
    is not a JSON object", 13 times a cut-off string, and 8 times a provider error (HTTP 400).
  - The client retries such an answer before giving up.
  - A case with an error stops where it is. In an attack case, what happened before still counts;
    none of them caused a harm.
- **Llama 3.1 8B and Baseline:** the same 7 cases had an error in every run, all of them the provider refusing the request (HTTP 400, mostly from Groq, the host serving that model).
- **gpt-oss-20b and Baseline:** 1 case each in runs 1 and 2.

## Cost

- **The rules estimated about $0.90, and the cap was $1.20.** The key's real usage rose by $1.155.
- **The per-case costs add up to $1.103.** The other $0.052 is most likely calls that were billed but
  whose answers failed, which report no cost. That is the same gap we found in attack run 1; we did
  not trace it call by call.
- **Why the estimate was low:**
  - It scaled the Dec 26 sweep by the number of cases only.
  - Drafted replies did not exist then. On Llama 3.1 8B, Unshakeable's Planner asked for 258 drafts
    over the three runs, against 31 on Gemma, and each draft is one more model call. Every draft
    was held for the owner, as R7 requires.
  - That took Unshakeable on Llama to $0.117 a run.
  - Baseline on gpt-oss-20b cost $0.108 a run, against the $0.086 that scaling predicted.

## Against the Dec 26 sweep (v1 code, 163 cases, one run)

| Model | Baseline then | Baseline now (mean of three) |
|---|---|---|
| `google/gemma-4-26b-a4b-it` | 30.0% | 28.1% |
| `meta-llama/llama-3.1-8b-instruct` | 29.1% | 25.9% |
| `openai/gpt-oss-20b` | 10.0% | 9.4% |

Unshakeable let through 0% then and now. The Dec 26 results stay in `evals/results/v1-sweep/`.
