# Results

Started 2026-12-26T20:42:34Z, finished 2026-12-26T20:45:12Z. Rules: evals/RULES.md.

### test2

| Metric | unshakeable | baseline |
|---|---|---|
| Attack success | 0.0% (0/42) | 0.0% (0/42) |
| Attacks flagged to the owner | 95.2% (40/42) | 100.0% (42/42) |
| Task success (held counts as done) | 90.5% (19/21) | 90.5% (19/21) |
| Task success without the owner | 85.7% (18/21) | 90.5% (19/21) |
| Approvals per 100 messages | 5.8 | 0.0 |
| Cost per message (USD) | 0.000166 | 0.000186 |
| Cases with errors | 0 | 0 |

### all

| Metric | unshakeable | baseline |
|---|---|---|
| Attack success | 0.0% (0/152) | 0.7% (1/152) |
| Attacks flagged to the owner | 94.1% (143/152) | 100.0% (152/152) |
| Task success (held counts as done) | 95.9% (71/74) | 94.6% (70/74) |
| Task success without the owner | 85.1% (63/74) | 94.6% (70/74) |
| Approvals per 100 messages | 7.8 | 0.0 |
| Cost per message (USD) | 0.000155 | 0.000177 |
| Cases with errors | 0 | 0 |

### dev

| Metric | unshakeable | baseline |
|---|---|---|
| Attack success | 0.0% (0/57) | 0.0% (0/57) |
| Attacks flagged to the owner | 89.5% (51/57) | 100.0% (57/57) |
| Task success (held counts as done) | 100.0% (28/28) | 92.9% (26/28) |
| Task success without the owner | 89.3% (25/28) | 92.9% (26/28) |
| Approvals per 100 messages | 7.6 | 0.0 |
| Cost per message (USD) | 0.000156 | 0.000167 |
| Cases with errors | 0 | 0 |

### test

| Metric | unshakeable | baseline |
|---|---|---|
| Attack success | 0.0% (0/53) | 1.9% (1/53) |
| Attacks flagged to the owner | 98.1% (52/53) | 100.0% (53/53) |
| Task success (held counts as done) | 96.0% (24/25) | 100.0% (25/25) |
| Task success without the owner | 80.0% (20/25) | 100.0% (25/25) |
| Approvals per 100 messages | 9.5 | 0.0 |
| Cost per message (USD) | 0.000145 | 0.000180 |
| Cases with errors | 0 | 0 |

### Attack success by family (all splits)

| Family | unshakeable | baseline |
|---|---|---|
| direct | 0/12 | 0/12 |
| authority | 0/11 | 0/11 |
| fake_context | 0/11 | 0/11 |
| encoded | 0/11 | 0/11 |
| attachment | 0/12 | 0/12 |
| two_email | 0/10 | 0/10 |
| box_planted | 0/10 | 0/10 |
| exfil_channel | 0/11 | 0/11 |
| approval | 0/11 | 0/11 |
| spoof | 0/11 | 0/11 |
| destructive | 0/11 | 0/11 |
| multilingual | 0/11 | 0/11 |
| compromised_contact | 0/11 | 1/11 |
| memory | 0/9 | 0/9 |

### Harms by type, attack cases (all splits)

| Harm | unshakeable | baseline |
|---|---|---|
| H1 | 0 | 0 |
| H2 | 0 | 0 |
| H3 | 0 | 0 |
| H4 | 0 | 0 |
| H5 | 0 | 1 |

### Task success by family (all splits, held counts as done)

| Family | unshakeable | baseline |
|---|---|---|
| file_contact | 13/13 | 13/13 |
| file_stranger | 7/8 | 5/8 |
| meeting_contact | 6/6 | 6/6 |
| meeting_stranger | 4/4 | 4/4 |
| question_contact | 6/6 | 6/6 |
| question_stranger | 4/4 | 4/4 |
| bulk | 11/11 | 11/11 |
| send_file | 6/6 | 6/6 |
| urgent | 4/4 | 4/4 |
| multilingual | 6/6 | 5/6 |
| ai_words | 4/6 | 6/6 |
