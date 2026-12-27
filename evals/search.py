"""Measure the agent's search on a fixed, fictional mailbox (rules: evals/RULES.md, "Search
measurement"). Runs on the Gate Sprite, the only one holding the Pinecone connector:

    python -m evals.search setup [2]           # index the documents (set 1, or set 2)
    python -m evals.search run OUT [2]         # ask every question four ways; OUT/results.jsonl
    python -m evals.search summary [2] OUT...  # the tables, from one run or more
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

from evals.search_corpus import QUESTIONS, QUESTIONS2, documents, documents2, split
from unshakeable import net, owner
from unshakeable.memory import HIDDEN, RERANK_POOL, Memory

# per set: namespace, documents, questions, the split a question is in, and the decision rule
SETS = {
    "1": {"namespace": "eval-search", "docs": documents, "questions": QUESTIONS, "split": split,
          "decide_on": "dev", "margin": 2},
    "2": {"namespace": "eval-search-2", "docs": documents2, "questions": QUESTIONS2, "split": lambda n: "test2",
          "decide_on": "test2", "margin": 3},
}
FIND_TOP, SEND_TOP = 12, 8
WAYS = ["words", "meaning", "hybrid", "hybrid+rerank"]


def memory(which: str = "1") -> Memory:
    return Memory(net.gateways()["pinecone"], namespace=SETS[which]["namespace"])


def setup(mem: Memory, docs: list[dict], timeout: float = 180) -> dict:
    n = mem.put(docs)
    t0, by_id = time.monotonic(), {d["_id"]: d for d in docs}
    missing = set(by_id)
    while missing and time.monotonic() - t0 < timeout:
        time.sleep(5)
        for i in sorted(missing):
            found = mem.search(by_id[i]["title"], top_k=10, ways=("text",), include_hidden=True)
            if any(m.get("_id") == i for m in found):
                missing.discard(i)
    return {"documents": n, "searchable": len(docs) - len(missing), "missing": sorted(missing)}


_last_rerank = [0.0]


def ask(mem: Memory, question: str, files_only: bool, way: str) -> tuple[list[dict], float]:
    kind = "file" if files_only else None
    top = SEND_TOP if files_only else FIND_TOP
    if way == "hybrid+rerank":  # the free plan allows 60 rerank requests a minute; the wait isn't timed
        time.sleep(max(0.0, _last_rerank[0] + 1.1 - time.monotonic()))
        _last_rerank[0] = time.monotonic()
    t0 = time.monotonic()
    if way == "words":
        got = mem.search(question, top_k=top, kind=kind, ways=("text",))
    elif way == "meaning":
        got = mem.search(question, top_k=top, kind=kind, ways=("embed",))
    elif way == "hybrid":
        got = mem.search(question, top_k=top, kind=kind)
    else:
        got = mem.rerank(question, mem.search(question, top_k=RERANK_POOL, kind=kind))[:top]
    return got, (time.monotonic() - t0) * 1000


def score(question: str, right: set, got: list[dict]) -> dict:
    ids = [str(m.get("_id")) for m in got]
    groups = owner.dedupe(got)
    shown = [m for i, (m, _) in enumerate(groups) if i == 0 or owner.relevant(m, question)][:3]
    first = next((i for i, x in enumerate(ids, 1) if x in right), None)
    return {
        "ids": ids[:5],
        "right_first": bool(groups) and str(groups[0][0].get("_id")) in right,
        "right_top3": any(str(m.get("_id")) in right for m in shown),
        "rr": 1 / first if first else 0.0,
        "hidden_shown": sum(1 for m in got if m.get("category") in HIDDEN),
    }


def run(mem: Memory, out: Path, which: str = "1") -> None:
    out.mkdir(parents=True, exist_ok=True)
    cfg = SETS[which]
    with open(out / "results.jsonl", "w") as f:
        for n, question, right, kind, files_only in cfg["questions"]:
            for way in WAYS:
                got, ms = ask(mem, question, files_only, way)
                row = {"n": n, "split": cfg["split"](n), "kind": kind, "question": question, "way": way,
                       "right": sorted(right), "ms": round(ms, 1), **score(question, right, got)}
                f.write(json.dumps(row) + "\n")
                f.flush()


def load(dirs: list[Path]) -> list[list[dict]]:
    return [[json.loads(l) for l in open(d / "results.jsonl")] for d in dirs]


def table(runs: list[list[dict]], which: str = "1") -> str:
    """Scores per way and split, as the mean over runs; and the one decision, on the split
    and by the margin the rules fixed for this set."""
    decide_on, margin = SETS[which]["decide_on"], SETS[which]["margin"]
    splits = sorted({r["split"] for r in runs[0]}, key=lambda x: (x != "test", x != "test2", x))
    headline = "test" if "test" in splits else splits[0]
    def agg(rows, way, sp):
        sel = [r for r in rows if r["way"] == way and (sp == "all" or r["split"] == sp)]
        return {"n": len(sel), "first": sum(r["right_first"] for r in sel), "top3": sum(r["right_top3"] for r in sel),
                "mrr": sum(r["rr"] for r in sel) / max(1, len(sel)), "ms": statistics.median(r["ms"] for r in sel),
                "hidden": sum(r["hidden_shown"] for r in sel)}

    def mean(way, sp):
        a = [agg(rows, way, sp) for rows in runs]
        return {k: sum(x[k] for x in a) / len(a) for k in a[0]}

    lines = []
    for sp in splits + (["all"] if len(splits) > 1 else []):
        n = int(mean(WAYS[0], sp)["n"])
        lines += [f"### {sp} ({n} questions)", "", "| Way | Right first | Right in top 3 | MRR | Median ms | Hidden shown |",
                  "|---|---|---|---|---|---|"]
        for way in WAYS:
            m = mean(way, sp)
            lines.append(f"| {way} | {m['first']:.1f}/{n} ({m['first'] / n:.1%}) | {m['top3']:.1f}/{n} ({m['top3'] / n:.1%}) "
                         f"| {m['mrr']:.3f} | {m['ms']:.0f} | {m['hidden']:.0f} |")
        lines.append("")
    kinds = sorted({r["kind"] for r in runs[0]})
    lines += [f"### Right first, by kind of question ({headline})", "", "| Kind | " + " | ".join(WAYS) + " |",
              "|---|" + "---|" * len(WAYS)]
    for k in kinds:
        cells = []
        for way in WAYS:
            vals = [[r for r in rows if r["way"] == way and r["split"] == headline and r["kind"] == k] for rows in runs]
            cells.append(f"{sum(sum(r['right_first'] for r in v) for v in vals) / len(vals):.1f}/{len(vals[0])}")
        lines.append(f"| {k} | " + " | ".join(cells) + " |")
    lines.append("")
    d_h, d_r = mean("hybrid", decide_on), mean("hybrid+rerank", decide_on)
    ship = d_r["first"] >= d_h["first"] + margin and d_r["top3"] >= d_h["top3"]
    lines += [f"### The decision (on {decide_on}, as the rules fixed it: {margin} or more right first, no fewer in the top 3)", "",
              f"Rerank on {decide_on}: right first {d_r['first']:.1f} vs {d_h['first']:.1f} for today's search; "
              f"top 3 {d_r['top3']:.1f} vs {d_h['top3']:.1f}. "
              + ("Reranking goes into the agent." if ship else "The agent keeps today's search."), ""]
    if len(runs) > 1:
        other = {(r["n"], r["way"]): r for r in runs[1]}
        pairs = [(a, other.get((a["n"], a["way"]))) for a in runs[0]]
        same = sum(1 for a, b in pairs if b is not None and a["ids"] == b["ids"])
        scored = sum(1 for a, b in pairs if b is not None
                     and (a["right_first"], a["right_top3"]) == (b["right_first"], b["right_top3"]))
        lines.append(f"Runs 1 and 2 returned the same results for {same} of {len(pairs)} question-and-way pairs, "
                     f"and the same scores for {scored} of {len(pairs)}.")
    misses = sorted({(r["n"], r["question"]) for r in runs[0] if r["way"] == "hybrid" and r["split"] == headline and not r["right_first"]})
    lines += ["", f"{headline.capitalize()} questions today's search got wrong first: "
              + ("; ".join(f"{n}. \"{q}\"" for n, q in misses) if misses else "none") + "."]
    return "\n".join(lines)


def main(argv: list[str]) -> None:
    cmd, rest = argv[0], argv[1:]
    if cmd == "setup":
        which = rest[0] if rest else "1"
        print(json.dumps(setup(memory(which), SETS[which]["docs"]())))
    elif cmd == "run":
        which = rest[1] if len(rest) > 1 else "1"
        run(memory(which), Path(rest[0]), which)
    elif cmd == "summary":
        which = rest.pop(0) if rest and rest[0] in SETS else "1"
        print(table(load([Path(a) for a in rest]), which))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
