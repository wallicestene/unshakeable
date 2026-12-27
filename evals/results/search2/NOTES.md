# Search measurement, second set: the reranking decision, Dec 27

Rules: `evals/RULES.md`, "Search measurement, second set", committed in 2713d31 before any
of these questions existed. The questions and documents (`evals/search_corpus.py`, set 2)
and the harness were committed in e5c6b7e before the first search. Tables: `summary.md`,
the mean of two runs.

## Why a second set

Set 1 couldn't decide on reranking: its 20 practice questions were too easy, since today's
search already got 19 of them right first. The rules forbid deciding on held-out questions
after seeing them, so set 1 kept today's search (`../search/NOTES.md`). Set 2 is 30 fresh
questions about 21 new emails, files and Library files, mixed in with set 1's 42 documents
as distractors. All 30 were held out, and the decision was made on them.

## Result

| Way | Right first | Right in top 3 | Median ms |
|---|---|---|---|
| words only (BM25) | 24/30 (80.0%) | 25/30 (83.3%) | 32 |
| meaning only (llama-text-embed-v2) | 27/30 (90.0%) | 27/30 (90.0%) | 52 |
| both, fused: today's search | 25/30 (83.3%) | 26/30 (86.7%) | 52 |
| both, then the top 20 reranked (bge-reranker-v2-m3) | **30/30 (100%)** | **30/30 (100%)** | 191 |

- Where reranking made the difference: vague questions (3 of 3 against 1 of 3), questions
  in another language than the document (3 of 3 against 1 of 3), and telling two similar
  documents apart (4 of 4 against 3 of 4).
- Today's search got these wrong first, and reranking got all of them right: "Sam's
  invoice", "parents meeting at school", "money for the goat", "anything happening at the
  flat this weekend", "who sent me money".
- The attack and spam emails were never shown, in any way of searching.
- The two runs returned the same results for 119 of 120 question-and-way pairs, and the
  same scores for all 120. The one difference was the 5th result of one words-only search.

## The decision, as the rules fixed it

Reranking was to go into the agent if it got at least 3 more right first than today's
search on these 30, and no fewer in the top 3. It got 30 against 25 right first, and 30
against 26 in the top 3, so **reranking goes into the agent**.

What ships is exactly what was measured: today's search for the top 20, reordered by the
reranker, cut to 12 for `find` and 8 for `send me` (`Memory.find`; the pool size is one
constant, shared with the harness). The owner's dashboard search uses it too. If Pinecone
refuses a rerank (the free plan allows 500 a month and 60 a minute), the agent answers
with today's search instead, and the audit log records `reranked: false`.

## Costs and limits

- Each owner search now takes one rerank request, about 140 ms more. Only the owner can
  search, so strangers can't spend the monthly allowance.
- About 60 reranks were used here, about 200 of the 500 this month in all.
- Still weak: "who wants me to bring chairs" from set 1, whose answer is a Swahili email,
  was missed by every way, reranking included.

## Corrected before publishing

The harness first printed "Runs 1 and 2 returned different results for every question
and way" when a single result differed. It now counts matching pairs. Set 1's
`summary.md` was regenerated with the corrected line; its numbers didn't change.
