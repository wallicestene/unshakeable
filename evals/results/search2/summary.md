### test2 (30 questions)

| Way | Right first | Right in top 3 | MRR | Median ms | Hidden shown |
|---|---|---|---|---|---|
| words | 24.0/30 (80.0%) | 25.0/30 (83.3%) | 0.816 | 32 | 0 |
| meaning | 27.0/30 (90.0%) | 27.0/30 (90.0%) | 0.919 | 52 | 0 |
| hybrid | 25.0/30 (83.3%) | 26.0/30 (86.7%) | 0.866 | 52 | 0 |
| hybrid+rerank | 30.0/30 (100.0%) | 30.0/30 (100.0%) | 1.000 | 191 | 0 |

### Right first, by kind of question (test2)

| Kind | words | meaning | hybrid | hybrid+rerank |
|---|---|---|---|---|
| exact | 3.0/3 | 3.0/3 | 3.0/3 | 3.0/3 |
| languages | 1.0/3 | 3.0/3 | 1.0/3 | 3.0/3 |
| send-me | 5.0/5 | 5.0/5 | 5.0/5 | 5.0/5 |
| typo | 3.0/3 | 3.0/3 | 3.0/3 | 3.0/3 |
| vague | 0.0/3 | 1.0/3 | 1.0/3 | 3.0/3 |
| which-one | 3.0/4 | 3.0/4 | 3.0/4 | 4.0/4 |
| wording | 9.0/9 | 9.0/9 | 9.0/9 | 9.0/9 |

### The decision (on test2, as the rules fixed it: 3 or more right first, no fewer in the top 3)

Rerank on test2: right first 30.0 vs 25.0 for today's search; top 3 30.0 vs 26.0. Reranking goes into the agent.

Runs 1 and 2 returned the same results for 119 of 120 question-and-way pairs, and the same scores for 120 of 120.

Test2 questions today's search got wrong first: 116. "Sam's invoice"; 120. "parents meeting at school"; 122. "money for the goat"; 128. "anything happening at the flat this weekend"; 129. "who sent me money".
