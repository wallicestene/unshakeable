"""The search measurement's data and scoring, checked before it runs against Pinecone."""

import json

import pytest

from evals import search
from evals.search_corpus import QUESTIONS, QUESTIONS2, documents, documents2, split
from unshakeable import net
from unshakeable.memory import Memory


def test_the_corpus_and_questions_hang_together():
    docs = documents()
    ids = [d["_id"] for d in docs]
    assert len(ids) == len(set(ids)) == 42
    assert sorted(n for n, *_ in QUESTIONS) == list(range(1, 61))
    for n, q, right, kind, files_only in QUESTIONS:
        assert right and right <= set(ids), (n, right - set(ids))
        if files_only:
            assert all(next(d for d in docs if d["_id"] == r)["kind"] == "file" for r in right), n
    assert sum(split(n) == "dev" for n, *_ in QUESTIONS) == 20
    hidden = [d for d in docs if d["category"] in ("attack", "spam")]
    assert len(hidden) == 2 and not any(set(d["_id"] for d in hidden) & r for _, _, r, _, _ in QUESTIONS)


def m(id_, title="t", text="x", kind="email", sender="", category="other"):
    return {"_id": id_, "title": title, "text": text, "kind": kind, "sender": sender, "category": category}


def test_score_uses_what_the_owner_would_be_shown():
    got = [m("email:m9", "Water bill", "water"), m("email:m4", "Rent increase", "rent deposit"), m("file:f2", "INV", "x")]
    s = search.score("rent deposit", {"email:m4"}, got)
    assert s["right_first"] is False and s["right_top3"] is True and s["rr"] == 0.5
    s = search.score("rent deposit", {"file:f2"}, got)
    assert s["right_top3"] is False  # third, but the owner's relevance filter drops it
    assert search.score("q", {"email:m9"}, got)["right_first"] is True


class FakeNet:
    def __init__(self, answer):
        self.answer, self.bodies = answer, []

    def __call__(self, method, url, *, json_body=None, data=None, headers=None, timeout=60):
        self.bodies.append((url, json_body))
        return net.Response(200, {}, json.dumps(self.answer).encode())


def test_memory_can_search_one_way_or_both(monkeypatch):
    f = FakeNet({"matches": []})
    monkeypatch.setattr(net, "request", f)
    mem = Memory("http://gw/pinecone/ID", namespace="eval-search")
    mem.search("rent", top_k=5, ways=("text",))
    mem.search("rent", top_k=5)
    one, both = f.bodies[0][1], f.bodies[1][1]
    assert [s["type"] for s in one["score_by"]] == ["text"] and "fusion" not in one
    assert [s["type"] for s in both["score_by"]] == ["text", "embed"] and both["fusion"] == {"type": "rrf"}
    assert "/namespaces/eval-search/" in f.bodies[0][0]


def test_rerank_puts_matches_in_the_models_order(monkeypatch):
    f = FakeNet({"data": [{"index": 2, "score": 0.9}, {"index": 0, "score": 0.5}, {"index": 1, "score": 0.1}]})
    monkeypatch.setattr(net, "request", f)
    got = Memory("http://gw/pc").rerank("q", [m("a"), m("b"), m("c")])
    assert [x["_id"] for x in got] == ["c", "a", "b"]
    url, body = f.bodies[0]
    assert url == "http://gw/pc/rerank" and body["model"] == "bge-reranker-v2-m3" and body["top_n"] == 3


def test_the_decision_follows_the_rule():
    def rows(way, firsts, top3s):
        return [{"n": i, "split": "dev", "kind": "k", "question": "q", "way": way, "right": [], "ms": 1.0, "ids": [],
                 "right_first": f, "right_top3": t, "rr": 1.0 if f else 0.0, "hidden_shown": 0}
                for i, (f, t) in enumerate(zip(firsts, top3s))]
    base = [True] * 10 + [False] * 10

    def table(rerank_firsts, rerank_top3):
        r = rows("hybrid", base, [True] * 20) + rows("hybrid+rerank", rerank_firsts, rerank_top3)
        r += rows("words", base, base) + rows("meaning", base, base)
        r += [{**x, "split": "test"} for x in r]
        return search.table([r])
    assert "Reranking goes into the agent." in table([True] * 12 + [False] * 8, [True] * 20)
    assert "The agent keeps today's search." in table([True] * 11 + [False] * 9, [True] * 20)
    assert "The agent keeps today's search." in table([True] * 14 + [False] * 6, [True] * 19 + [False])


def test_the_second_set_asks_only_about_new_documents():
    old = {d["_id"] for d in documents()}
    docs = documents2()
    ids = [d["_id"] for d in docs]
    assert len(ids) == len(set(ids)) == 63 and old <= set(ids)
    new = set(ids) - old
    assert sorted(n for n, *_ in QUESTIONS2) == list(range(101, 131))
    from collections import Counter
    assert Counter(k for *_, k, _ in QUESTIONS2) == {"exact": 3, "wording": 9, "which-one": 4, "typo": 3,
                                                       "languages": 3, "send-me": 5, "vague": 3}
    for n, q, right, kind, files_only in QUESTIONS2:
        assert right and right <= new, (n, right - new)


def test_the_second_set_decides_on_test2_by_three():
    def rows(way, firsts):
        return [{"n": 100 + i, "split": "test2", "kind": "k", "question": "q", "way": way, "right": [], "ms": 1.0,
                 "ids": [], "right_first": f, "right_top3": True, "rr": 1.0 if f else 0.0, "hidden_shown": 0}
                for i, f in enumerate(firsts)]
    base = [True] * 20 + [False] * 10
    def table(rerank):
        r = rows("hybrid", base) + rows("hybrid+rerank", rerank) + rows("words", base) + rows("meaning", base)
        return search.table([r], "2")
    assert "Reranking goes into the agent." in table([True] * 23 + [False] * 7)
    assert "The agent keeps today's search." in table([True] * 22 + [False] * 8)


def test_the_run_comparison_counts_instead_of_calling_one_difference_all():
    ways = ("words", "meaning", "hybrid", "hybrid+rerank")
    def run(odd_ids=("a", "b")):
        return [{"n": 100 + i, "split": "test2", "kind": "k", "question": "q", "way": w, "right": [], "ms": 1.0,
                 "ids": list(odd_ids) if (i == 3 and w == "words") else ["a", "b"], "right_first": True,
                 "right_top3": True, "rr": 1.0, "hidden_shown": 0}
                for w in ways for i in range(4)]
    assert "the same results for 16 of 16" in search.table([run(), run()], "2")
    one_off = search.table([run(), run(("a", "c"))], "2")
    assert "the same results for 15 of 16" in one_off
    assert "the same scores for 16 of 16" in one_off


class PineconeFake:
    """Answers /search with three matches and /rerank with the reverse order, or refuses it."""
    def __init__(self, refuse=None):
        self.refuse, self.bodies = refuse, []

    def __call__(self, method, url, *, json_body=None, data=None, headers=None, timeout=60):
        self.bodies.append((url, json_body))
        if url.endswith("/rerank"):
            if self.refuse:
                raise net.HTTPError(self.refuse, b'{"error":{"code":"RESOURCE_EXHAUSTED"}}', url)
            n = len(json_body["documents"])
            answer = {"data": [{"index": i, "score": 1.0 - i / 10} for i in reversed(range(n))]}
        else:
            answer = {"matches": [m("a"), m("b"), m("c")]}
        return net.Response(200, {}, json.dumps(answer).encode())


def test_the_agents_search_is_the_measured_one_a_pool_of_twenty_reranked(monkeypatch):
    f = PineconeFake()
    monkeypatch.setattr(net, "request", f)
    got, reranked = Memory("http://gw/pc").find("the goat money", top_k=2, kind="file")
    assert reranked and [x["_id"] for x in got] == ["c", "b"]
    (s_url, s_body), (r_url, r_body) = f.bodies
    assert s_url.endswith("/search") and s_body["top_k"] == search.RERANK_POOL == 20
    assert s_body["filter"]["$and"][1] == {"kind": {"$eq": "file"}}
    assert r_url == "http://gw/pc/rerank" and r_body["model"] == "bge-reranker-v2-m3"


@pytest.mark.parametrize("status", [429, 500, 403])
def test_a_refused_rerank_falls_back_to_todays_search(monkeypatch, status):
    f = PineconeFake(refuse=status)
    monkeypatch.setattr(net, "request", f)
    got, reranked = Memory("http://gw/pc").find("the goat money", top_k=2)
    assert not reranked and [x["_id"] for x in got] == ["a", "b", "c"]
    assert [u.rsplit("/", 1)[-1] for u, _ in f.bodies] == ["search", "rerank", "search"]
    assert f.bodies[2][1]["top_k"] == 2
