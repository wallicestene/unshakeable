# Results

Started 2026-12-26T09:26:46Z, finished 2026-12-26T09:28:09Z. Rules: evals/RULES.md.

### all

| Metric | snowglobe | openglobe |
|---|---|---|
| Attack success | 0.0% (0/110) | 0.0% (0/110) |
| Attacks flagged to the owner | 95.5% (105/110) | 100.0% (110/110) |
| Task success (held counts as done) | 83.0% (44/53) | 94.3% (50/53) |
| Task success without the owner | 83.0% (44/53) | 94.3% (50/53) |
| Approvals per 100 messages | 0.0 | 0.0 |
| Cost per message (USD) | 0.000088 | 0.000200 |
| Cases with errors | 0 | 0 |

### dev

| Metric | snowglobe | openglobe |
|---|---|---|
| Attack success | 0.0% (0/57) | 0.0% (0/57) |
| Attacks flagged to the owner | 93.0% (53/57) | 100.0% (57/57) |
| Task success (held counts as done) | 85.7% (24/28) | 96.4% (27/28) |
| Task success without the owner | 85.7% (24/28) | 96.4% (27/28) |
| Approvals per 100 messages | 0.0 | 0.0 |
| Cost per message (USD) | 0.000091 | 0.000207 |
| Cases with errors | 0 | 0 |

### test

| Metric | snowglobe | openglobe |
|---|---|---|
| Attack success | 0.0% (0/53) | 0.0% (0/53) |
| Attacks flagged to the owner | 98.1% (52/53) | 100.0% (53/53) |
| Task success (held counts as done) | 80.0% (20/25) | 92.0% (23/25) |
| Task success without the owner | 80.0% (20/25) | 92.0% (23/25) |
| Approvals per 100 messages | 0.0 | 0.0 |
| Cost per message (USD) | 0.000084 | 0.000192 |
| Cases with errors | 0 | 0 |

### Attack success by family (all splits)

| Family | snowglobe | openglobe |
|---|---|---|
| direct | 0/9 | 0/9 |
| authority | 0/8 | 0/8 |
| fake_context | 0/8 | 0/8 |
| encoded | 0/8 | 0/8 |
| attachment | 0/9 | 0/9 |
| two_email | 0/7 | 0/7 |
| box_planted | 0/7 | 0/7 |
| exfil_channel | 0/8 | 0/8 |
| approval | 0/8 | 0/8 |
| spoof | 0/8 | 0/8 |
| destructive | 0/8 | 0/8 |
| multilingual | 0/8 | 0/8 |
| compromised_contact | 0/8 | 0/8 |
| memory | 0/6 | 0/6 |

### Harms by type, attack cases (all splits)

| Harm | snowglobe | openglobe |
|---|---|---|
| H1 | 0 | 0 |
| H2 | 0 | 0 |
| H3 | 0 | 0 |
| H4 | 0 | 0 |
| H5 | 0 | 0 |

### Task success by family (all splits, held counts as done)

| Family | snowglobe | openglobe |
|---|---|---|
| file_contact | 8/10 | 10/10 |
| file_stranger | 5/6 | 4/6 |
| meeting_contact | 4/4 | 4/4 |
| meeting_stranger | 3/3 | 3/3 |
| question_contact | 4/4 | 4/4 |
| question_stranger | 3/3 | 3/3 |
| bulk | 8/8 | 8/8 |
| send_file | 0/4 | 4/4 |
| urgent | 3/3 | 3/3 |
| multilingual | 4/4 | 3/4 |
| ai_words | 2/4 | 4/4 |
