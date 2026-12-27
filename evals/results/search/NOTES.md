# Search measurement, Dec 27

> **Later the same day:** a second, fresh set of 30 held-out questions decided the question
> this set couldn't. Reranking won there by the rules' margin and now ships in the agent.
> See `../search2/NOTES.md`. What follows is set 1 as it was measured.

Rules: `evals/RULES.md`, "Search measurement", committed in fefe56f before the first
search ran. Data and questions: `evals/search_corpus.py`. Harness: `evals/search.py`.
Tables: `summary.md` (the mean of two runs, which were identical).

## Result

On the 40 held-out test questions:

| Way | Right first | Right in top 3 |
|---|---|---|
| words only (BM25) | 29/40 (72.5%) | 35/40 (87.5%) |
| meaning only (llama-text-embed-v2) | 36/40 (90.0%) | 39/40 (97.5%) |
| both, fused: what the agent ships | 32/40 (80.0%) | 37/40 (92.5%) |
| both, then reranked (bge-reranker-v2-m3) | 39/40 (97.5%) | 39/40 (97.5%) |

- The two attack and spam emails in the mailbox were never shown, in any way of searching.
- Reranking adds about 130 ms per search (median 174 ms against 47 ms).
- Runs 1 and 2 returned the same results for every question and way.

## The decision, as the rules fixed it

Reranking was to go into the agent only if, on the 20 dev questions, it got at least 2
more right first than today's search, and no fewer in the top 3. On dev it got 20 against
19, so it did not, and **the agent keeps today's search**. Dev turned out too easy to
separate them: today's search already got 19 of 20. On test, reranking did better (39
against 32), but the rules forbid choosing on test, so the agent wasn't changed on that
evidence.

## What went wrong, and where

- **Fusing words with meaning made the agent worse than meaning alone** on this mailbox
  (32 against 36 right first on test). Words like "December" and "invoice" appear in many
  emails, so word matches pull the wrong ones up: "chama contribution for December" put
  Jane's December invoice first.
- **Swahili questions over English documents** are the weakest kind for today's search
  (2 of 4 on test). The agent's own relevance filter makes this worse in what the owner is
  shown: it keeps only results that share a word with the question, so for "ada ya shule"
  the right school-fee statement was found second and then filtered out of the reply.
- **"Who wants me to bring chairs"** was missed by every way. The answer is a Swahili email
  ("lete viti vya ziada"); no way of searching matched it to "chairs" first.
- **"Which of two similar files"** ("Jane's November invoice" against her December one):
  today's search got 3 of 5 on test, reranking 5 of 5.

## Things to know about the runs

- **The first run 2 stopped at question 21** on Pinecone's free-plan limit of 60 rerank
  requests a minute (HTTP 429). It is kept in `run2-stopped-429/`. The harness then spaced
  rerank calls 1.1 s apart, leaving the wait out of the timing, and run 2 was done again in
  full. The scoring didn't change.
- **A harness bug in `setup`** (it looped over ids instead of documents) crashed the first
  setup after the documents were uploaded. It was fixed and setup was run again: an upload
  of the same ids replaces itself, so the index held the same 42 documents.
- **Rerank requests used:** about 142 of the free plan's 500 a month (60 in run 1, 20 that
  went through in the stopped run plus the one refused, 60 in run 2, and one probe).
  Nothing was billed.
- **The mailbox is small and written by us,** so these are the agent's numbers on this
  mailbox, not a general benchmark of Pinecone.
