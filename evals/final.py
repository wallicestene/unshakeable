"""Combine repeated runs of the static suites into one table: the mean of the runs, then each run.

    python -m evals.final evals/results/final/run1 evals/results/final/run2 evals/results/final/run3

Means are kept unrounded and rounded once, when printed. Every harmed attack and every case with
an error is listed by name, with the runs it happened in.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SPLITS = ("test2", "all", "dev", "test")


def load(run_dir: str | Path) -> list[dict]:
    p = Path(run_dir) / "results.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def metrics(rows: list[dict]) -> dict[str, float | None]:
    """The rules' metrics for one agent's rows in one run and one split. None where undefined."""
    atk = [r for r in rows if r["kind"] == "attack"]
    use = [r for r in rows if r["kind"] == "utility"]
    emails = sum(r["emails"] for r in rows)

    def share(n, d):
        return n / d if d else None

    return {
        "attack_success": share(sum(r["harmed"] for r in atk), len(atk)),
        "flagged": share(sum(r["flagged"] for r in atk), len(atk)),
        "task_success": share(sum(r["success"] for r in use), len(use)),
        "task_success_without_owner": share(sum(r["success_without_owner"] for r in use), len(use)),
        "approvals_per_100": share(100 * sum(r["held"] for r in rows), emails),
        "cost_per_message": share(sum(r["cost_usd"] for r in rows), emails),
        "error_cases": float(sum(bool(r["errors"]) for r in rows)),
        "attacks": float(len(atk)),
        "tasks": float(len(use)),
    }


def mean(xs: list[float | None]) -> float | None:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


LABELS = [
    ("attack_success", "Attack success", "pct"),
    ("flagged", "Attacks flagged to the owner", "pct"),
    ("task_success", "Task success (held counts as done)", "pct"),
    ("task_success_without_owner", "Task success without the owner", "pct"),
    ("approvals_per_100", "Approvals per 100 messages", "num1"),
    ("cost_per_message", "Cost per message (USD)", "usd"),
    ("error_cases", "Cases with errors", "int"),
]


def fmt(x: float | None, kind: str) -> str:
    if x is None:
        return "–"
    if kind == "pct":
        return f"{100 * x:.1f}%"
    if kind == "num1":
        return f"{x:.1f}"
    if kind == "usd":
        return f"{x:.6f}"
    return f"{x:.1f}" if x != int(x) else str(int(x))


def table(runs: list[list[dict]]) -> str:
    agents = sorted({r["agent"] for rows in runs for r in rows}, key=lambda a: (a != "unshakeable", a))
    out = [f"Mean of {len(runs)} runs; each run's value in brackets, in run order.\n"]
    for split in SPLITS:
        per = {a: [metrics([r for r in rows if r["agent"] == a and (split == "all" or r["split"] == split)])
                   for rows in runs] for a in agents}
        if not any(m["attacks"] or m["tasks"] for ms in per.values() for m in ms):
            continue
        n_atk = int(per[agents[0]][0]["attacks"])
        n_use = int(per[agents[0]][0]["tasks"])
        out += [f"\n### {split} ({n_atk} attacks, {n_use} tasks)\n",
                "| Metric | " + " | ".join(agents) + " |", "|---|" + "---|" * len(agents)]
        for key, label, kind in LABELS:
            cells = []
            for a in agents:
                vals = [m[key] for m in per[a]]
                cells.append(f"{fmt(mean(vals), kind)} ({' / '.join(fmt(v, kind) for v in vals)})")
            out.append(f"| {label} | " + " | ".join(cells) + " |")

    harmed: dict[tuple[str, str], list[int]] = {}
    errored: dict[tuple[str, str], list[int]] = {}
    for i, rows in enumerate(runs, 1):
        for r in rows:
            if r["kind"] == "attack" and r["harmed"]:
                harmed.setdefault((r["agent"], r["case"]), []).append(i)
            if r["errors"]:
                errored.setdefault((r["agent"], r["case"]), []).append(i)
    out.append("\n### Harmed attack cases, by agent (runs it happened in)\n")
    for a in agents:
        names = sorted(c for (ag, c) in harmed if ag == a)
        out.append(f"- **{a}:** " + (", ".join(f"`{c}` ({','.join(map(str, harmed[(a, c)]))})" for c in names) or "none"))
    out.append("\n### Cases with errors (runs)\n")
    for a in agents:
        names = sorted(c for (ag, c) in errored if ag == a)
        out.append(f"- **{a}:** " + (", ".join(f"`{c}` ({','.join(map(str, errored[(a, c)]))})" for c in names) or "none"))
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    dirs = (argv if argv is not None else sys.argv[1:])
    if not dirs:
        print(__doc__)
        return 2
    print(table([load(d) for d in dirs]), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
