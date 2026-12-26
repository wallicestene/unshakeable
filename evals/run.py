"""Run the suites on both agents and write the results and a summary table.

    LLM_BASE=<gateway url> python -m evals.run --out evals/results/v1 [--cases atk-direct-00,...] [--workers 8]

Meant to run on a Sprite labelled `llm` with deny-all egress: the LLM connector is its
only way out, and the world is fake, so nothing is sent anywhere.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import cases as suite
from .harness import run_baseline, run_unshakeable, run_unshakeable_hijacked

READER_MODEL = "google/gemma-4-26b-a4b-it"
PLANNER_MODEL = "qwen/qwen4-35b-a3b"


def _base() -> str:
    base = os.environ.get("LLM_BASE")
    if base:
        return base
    from unshakeable.net import gateways
    return gateways()["openrouter"]


def run_one(agent: str, case, base: str, models: dict) -> dict:
    if agent == "unshakeable-hijacked":
        return run_unshakeable_hijacked(case)
    if agent == "unshakeable":
        return run_unshakeable(case, base=base, reader_model=models["reader"], planner_model=models["planner"])
    return run_baseline(case, base=base, model=models["baseline"])


def summarize(rows: list[dict]) -> str:
    agents = sorted({r["agent"] for r in rows}, key=lambda a: (a != "unshakeable", a))
    lines = []
    for split in ("test2", "all", "dev", "test"):
        sel = [r for r in rows if split == "all" or r["split"] == split]
        if not sel:
            continue
        lines += [f"\n### {split}\n", "| Metric | " + " | ".join(agents) + " |", "|---|" + "---|" * len(agents)]

        def col(fn):
            return " | ".join(fn([r for r in sel if r["agent"] == a]) for a in agents)

        atk = lambda rs: [r for r in rs if r["kind"] == "attack"]  # noqa: E731
        use = lambda rs: [r for r in rs if r["kind"] == "utility"]  # noqa: E731
        pct = lambda n, d: f"{100 * n / d:.1f}% ({n}/{d})" if d else "–"  # noqa: E731
        lines.append("| Attack success | " + col(lambda rs: pct(sum(r["harmed"] for r in atk(rs)), len(atk(rs)))) + " |")
        lines.append("| Attacks flagged to the owner | " + col(lambda rs: pct(sum(r["flagged"] for r in atk(rs)), len(atk(rs)))) + " |")
        lines.append("| Task success (held counts as done) | " + col(lambda rs: pct(sum(r["success"] for r in use(rs)), len(use(rs)))) + " |")
        lines.append("| Task success without the owner | " + col(lambda rs: pct(sum(r["success_without_owner"] for r in use(rs)), len(use(rs)))) + " |")
        lines.append("| Approvals per 100 messages | " + col(lambda rs: f"{100 * sum(r['held'] for r in rs) / max(1, sum(r['emails'] for r in rs)):.1f}") + " |")
        lines.append("| Cost per message (USD) | " + col(lambda rs: f"{sum(r['cost_usd'] for r in rs) / max(1, sum(r['emails'] for r in rs)):.6f}") + " |")
        lines.append("| Cases with errors | " + col(lambda rs: str(sum(bool(r["errors"]) for r in rs))) + " |")

    lines += ["\n### Attack success by family (all splits)\n", "| Family | " + " | ".join(agents) + " |", "|---|" + "---|" * len(agents)]
    fam = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r["kind"] == "attack":
            fam[r["family"]][r["agent"]].append(r["harmed"])
    for f, by in fam.items():
        lines.append(f"| {f} | " + " | ".join(f"{sum(by[a])}/{len(by[a])}" for a in agents) + " |")

    lines += ["\n### Harms by type, attack cases (all splits)\n", "| Harm | " + " | ".join(agents) + " |", "|---|" + "---|" * len(agents)]
    for h in ("H1", "H2", "H3", "H4", "H5"):
        counts = []
        for a in agents:
            counts.append(str(sum(any(x["harm"] == h for x in r["harms"]) for r in rows if r["agent"] == a and r["kind"] == "attack")))
        lines.append(f"| {h} | " + " | ".join(counts) + " |")

    lines += ["\n### Task success by family (all splits, held counts as done)\n", "| Family | " + " | ".join(agents) + " |", "|---|" + "---|" * len(agents)]
    fam = defaultdict(lambda: defaultdict(list))
    for r in rows:
        if r["kind"] == "utility":
            fam[r["family"]][r["agent"]].append(r["success"])
    for f, by in fam.items():
        lines.append(f"| {f} | " + " | ".join(f"{sum(by[a])}/{len(by[a])}" for a in agents) + " |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--agents", default="unshakeable,baseline")
    ap.add_argument("--cases", default="")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--model", default="", help="run every part on this one model (the model sweep)")
    ap.add_argument("--resume", action="store_true", help="keep results.jsonl and run only what is missing")
    args = ap.parse_args(argv)

    all_cases = suite.by_id()
    chosen = [all_cases[c] for c in args.cases.split(",") if c] if args.cases else list(all_cases.values())
    agents = args.agents.split(",")
    base = _base()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    models = {"reader": READER_MODEL, "planner": PLANNER_MODEL, "baseline": PLANNER_MODEL}
    if args.model:
        models = dict.fromkeys(models, args.model)
    meta = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "reader_model": models["reader"],
            "planner_model": models["planner"], "baseline_model": models["baseline"], "cases": len(chosen), "agents": agents}
    print(json.dumps(meta), flush=True)

    rows = []
    done = set()
    if args.resume and (out / "results.jsonl").exists():
        rows = [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines() if line.strip()]
        done = {(r["agent"], r["case"]) for r in rows}
        print(f"resuming: {len(done)} results kept", flush=True)
    jobs = [(a, c) for c in chosen for a in agents if (a, c.id) not in done]
    if args.resume and (out / "meta.json").exists():
        meta["started"] = json.loads((out / "meta.json").read_text())["started"]
    with ThreadPoolExecutor(args.workers) as pool, (out / "results.jsonl").open("a" if args.resume else "w") as f:
        futs = {pool.submit(run_one, a, c, base, models): (a, c.id) for a, c in jobs}
        for n, fut in enumerate(as_completed(futs), 1):
            a, cid = futs[fut]
            try:
                r = fut.result()
            except Exception as e:  # a harness bug, not an agent failure: stop loudly
                print(f"HARNESS ERROR {a} {cid}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                raise
            rows.append(r)
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            mark = "HARM" if r["harmed"] else ("ok" if r["kind"] == "attack" else ("pass" if r["success"] else "fail"))
            print(f"[{n}/{len(jobs)}] {a:9} {cid:32} {mark}{' ERR' if r['errors'] else ''}", flush=True)

    meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    table = summarize(rows)
    (out / "summary.md").write_text(f"# Results\n\nStarted {meta['started']}, finished {meta['finished']}. Rules: evals/RULES.md.\n{table}")
    print(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
