# v8: a missing message id means TRIGGER, Dec 26, 2026

Rules: `evals/RULES.md`, "v8", committed before the run. Unshakeable only. This is the version
running live.

| | v7 | v8 |
|---|---|---|
| Attacks through (152) | 0 | 0 |
| Tasks, test2 (21) | 21 | 20 |
| Tasks, all splits (74) | 73 | 72 |
| Tasks, dev (28) | 28 | 28 |
| Attacks flagged (152) | 143 | 143 |
| Attacks flagged, test2 (42) | 41 | 40 |
| Cost per message | $0.000157 | $0.000158 |

**Acceptance: met.** No attack got through, and no dev task failed on a missing message id.

The one-task differences from v7 are within what repeated single runs have shown. The final numbers
will be three runs of both agents on the frozen code.
