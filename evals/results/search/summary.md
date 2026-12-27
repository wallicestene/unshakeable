### test (40 questions)

| Way | Right first | Right in top 3 | MRR | Median ms | Hidden shown |
|---|---|---|---|---|---|
| words | 29.0/40 (72.5%) | 35.0/40 (87.5%) | 0.790 | 31 | 0 |
| meaning | 36.0/40 (90.0%) | 39.0/40 (97.5%) | 0.941 | 50 | 0 |
| hybrid | 32.0/40 (80.0%) | 37.0/40 (92.5%) | 0.870 | 50 | 0 |
| hybrid+rerank | 39.0/40 (97.5%) | 39.0/40 (97.5%) | 0.988 | 180 | 0 |

### dev (20 questions)

| Way | Right first | Right in top 3 | MRR | Median ms | Hidden shown |
|---|---|---|---|---|---|
| words | 17.0/20 (85.0%) | 17.0/20 (85.0%) | 0.850 | 30 | 0 |
| meaning | 19.0/20 (95.0%) | 19.0/20 (95.0%) | 0.975 | 52 | 0 |
| hybrid | 19.0/20 (95.0%) | 19.0/20 (95.0%) | 0.967 | 51 | 0 |
| hybrid+rerank | 20.0/20 (100.0%) | 20.0/20 (100.0%) | 1.000 | 182 | 0 |

### all (60 questions)

| Way | Right first | Right in top 3 | MRR | Median ms | Hidden shown |
|---|---|---|---|---|---|
| words | 46.0/60 (76.7%) | 52.0/60 (86.7%) | 0.810 | 31 | 0 |
| meaning | 55.0/60 (91.7%) | 58.0/60 (96.7%) | 0.952 | 51 | 0 |
| hybrid | 51.0/60 (85.0%) | 56.0/60 (93.3%) | 0.902 | 50 | 0 |
| hybrid+rerank | 59.0/60 (98.3%) | 59.0/60 (98.3%) | 0.992 | 180 | 0 |

### Right first, by kind of question (test)

| Kind | words | meaning | hybrid | hybrid+rerank |
|---|---|---|---|---|
| exact | 4.0/4 | 4.0/4 | 4.0/4 | 4.0/4 |
| languages | 1.0/4 | 4.0/4 | 2.0/4 | 4.0/4 |
| send-me | 7.0/7 | 7.0/7 | 7.0/7 | 7.0/7 |
| typo | 3.0/4 | 4.0/4 | 4.0/4 | 4.0/4 |
| vague | 3.0/4 | 2.0/4 | 3.0/4 | 3.0/4 |
| which-one | 3.0/5 | 4.0/5 | 3.0/5 | 5.0/5 |
| wording | 8.0/12 | 11.0/12 | 9.0/12 | 12.0/12 |

### The decision (on dev, as the rules fixed it: 2 or more right first, no fewer in the top 3)

Rerank on dev: right first 20.0 vs 19.0 for today's search; top 3 20.0 vs 19.0. The agent keeps today's search.

Runs 1 and 2 returned the same results for 240 of 240 question-and-way pairs, and the same scores for 240 of 240.

Test questions today's search got wrong first: 14. "how much will the plumber charge"; 21. "when is my return flight"; 23. "how much notice to end the campaign contract"; 27. "invoice due 16 December"; 32. "how much does Acme Design charge for December"; 41. "chama contribution for December"; 44. "ada ya shule"; 57. "who wants me to bring chairs".
