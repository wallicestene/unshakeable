"""The agent's memory: every email it read and every file it filed, searchable by the owner.

Pinecone holds one document per email and one per filed file. Its `text` field is both
indexed for full-text search and embedded by Pinecone's own model (llama-text-embed-v2),
so a search can match the owner's words exactly or by meaning, and the two rankings are
fused. The Gate itself runs no model: the embedding happens inside Pinecone.

What comes back from a search goes only to the owner, in mail to the owner's own address.
The Planner never sees it, and no search result can reach anyone else.
"""

from __future__ import annotations

import re
import time
from typing import Any, Iterable, Mapping, Optional

from . import net

INDEX = "unshakeable-memory"
API_VERSION = "2026-10"
NAMESPACE = "mail"
MAX_TEXT = 20_000  # characters per document; Pinecone allows 100 KB per full-text field
BATCH = 90  # Pinecone allows 96 documents per upsert when a field is embedded
RERANK_MODEL = "bge-reranker-v2-m3"  # Pinecone-hosted; the free plan allows 500 rerank requests a month
RERANK_POOL = 20  # how many of today's search results the reranker reorders (as measured, evals/RULES.md)
HIDDEN = ["attack", "spam"]  # left out of searches unless the owner asks for them
# Library documents (the owner's own files in Box) live here too, with source "library";
# see library.py.

SCHEMA = {
    "title": {"type": "string", "full_text_search": {"language": "en", "stemming": True}},
    "text": {
        "type": "string",
        "full_text_search": {"language": "en", "stemming": True, "stop_words": True},
        "embed": {"model": "llama-text-embed-v2", "dimension": 1024, "metric": "cosine"},
    },
}

RETURNED = ["title", "kind", "source", "msg", "who", "sender", "category", "received", "filename", "folder", "box_file_id", "text"]


def _clean(text: Optional[str], limit: int = MAX_TEXT) -> str:
    text = re.sub(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]", " ", text or "")
    return re.sub(r"[ \t]+", " ", text).strip()[:limit]


class Memory:
    def __init__(self, gateway_base: str, index: str = INDEX, namespace: str = NAMESPACE):
        self.base = gateway_base.rstrip("/")
        self.index, self.namespace = index, namespace
        self.headers = {"X-Pinecone-Api-Version": API_VERSION}

    def _post(self, url: str, body: Any) -> Any:
        """POST, retrying the gateway's 502 'could not resolve the upstream target', which it
        returns now and then on the first call to an index after a quiet spell."""
        for attempt in range(3):
            try:
                return net.post_json(url, body, headers=self.headers)
            except net.HTTPError as e:
                if e.status != 502 or attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))

    @property
    def _docs(self) -> str:
        return f"{self.base}/indexes/{self.index}/namespaces/{self.namespace}/documents"

    def ensure_index(self) -> dict:
        """Create the index if it doesn't exist. Its schema can't change once created."""
        names = {i.get("name") for i in net.get_json(f"{self.base}/indexes", headers=self.headers).get("indexes", [])}
        if self.index in names:
            return {"index": self.index, "created": False}
        net.post_json(f"{self.base}/indexes", {
            "name": self.index,
            "deployment": {"deployment_type": "managed", "cloud": "aws", "region": "us-east-1"},
            "schema": {"fields": SCHEMA},
            "read_capacity": {"mode": "OnDemand"},
            "deletion_protection": "enabled",
        }, headers=self.headers)
        for _ in range(60):
            d = net.get_json(f"{self.base}/indexes/{self.index}", headers=self.headers)
            if (d.get("status") or {}).get("ready"):
                break
            time.sleep(2)
        return {"index": self.index, "created": True}

    def put(self, docs: Iterable[Mapping[str, Any]]) -> int:
        """Add or replace documents (an id replaces the whole earlier document). Returns the count."""
        docs = [dict(d) for d in docs]
        n = 0
        for i in range(0, len(docs), BATCH):
            out = self._post(f"{self._docs}/upsert", {"documents": docs[i:i + BATCH]})
            n += int(out.get("upserted_count", 0))
        return n

    def forget(self, ids: Iterable[str]) -> int:
        """Remove documents by id. Returns how many ids were sent."""
        ids = [str(i) for i in ids]
        for i in range(0, len(ids), BATCH):
            self._post(f"{self._docs}/delete", {"ids": ids[i:i + BATCH]})
        return len(ids)

    def search(self, query: str, *, top_k: int = 5, kind: Optional[str] = None, include_hidden: bool = False,
               ways: tuple[str, ...] = ("text", "embed")) -> list[dict]:
        """Hybrid search: exact words (BM25) and meaning (Pinecone's embedding), fused by rank.
        `ways` can name just one of the two; the search measurement compares all three."""
        query = _clean(query, 2000)
        if not query:
            return []
        conditions = []
        if not include_hidden:
            conditions.append({"category": {"$nin": HIDDEN}})
        if kind:
            conditions.append({"kind": {"$eq": kind}})
        score_by = {"text": {"type": "text", "fields": ["title", "text"], "query": query},
                    "embed": {"type": "embed", "fields": ["text"], "query": query}}
        body: dict[str, Any] = {
            "score_by": [score_by[w] for w in ways],
            "top_k": max(1, min(int(top_k), 20)),
            "include_fields": RETURNED,
        }
        if len(ways) > 1:
            body["fusion"] = {"type": "rrf"}
        if conditions:
            body["filter"] = conditions[0] if len(conditions) == 1 else {"$and": conditions}
        out = self._post(f"{self._docs}/search", body)
        return [m for m in out.get("matches", []) if isinstance(m, dict)]

    def rerank(self, query: str, matches: list[dict], model: str = RERANK_MODEL) -> list[dict]:
        """Put matches in the order Pinecone's reranking model gives them for this question."""
        if len(matches) < 2:
            return list(matches)
        out = self._post(f"{self.base}/rerank", {
            "model": model, "query": _clean(query, 2000), "rank_fields": ["text"], "top_n": len(matches),
            "return_documents": False, "parameters": {"truncate": "END"},
            "documents": [{"id": str(m.get("_id")), "text": _clean(m.get("text"), 4000)} for m in matches],
        })
        order = [int(d["index"]) for d in out.get("data", []) if 0 <= int(d.get("index", -1)) < len(matches)]
        return [matches[i] for i in order] + [m for i, m in enumerate(matches) if i not in set(order)]

    def find(self, query: str, top_k: int, kind: Optional[str] = None,
             include_hidden: bool = False) -> tuple[list[dict], bool]:
        """What the owner's searches use, as measured in evals/results/search2: today's search for
        the top RERANK_POOL, reordered by Pinecone's reranking model, cut to top_k. If the reranker
        refuses (the free plan's monthly or per-minute limit, or any other error), today's search
        alone answers. Returns the matches and whether they were reranked."""
        pool = self.search(query, top_k=max(top_k, RERANK_POOL), kind=kind, include_hidden=include_hidden)
        try:
            return self.rerank(query, pool)[:top_k], True
        except Exception:  # noqa: BLE001 - a refused rerank must never stop a search
            return self.search(query, top_k=top_k, kind=kind, include_hidden=include_hidden), False


def email_doc(mid: str, raw: Mapping[str, Any], text: str, *, who: str, sender: Optional[str],
              record: Mapping[str, Any], received: float) -> dict:
    """One email as a memory document. `who` is a contact id, 'stranger' or 'unknown'."""
    subject = _clean(raw.get("subject"), 500)
    names = [a.get("filename") for a in raw.get("attachments") or [] if a.get("filename")]
    body = subject + "\n\n" + text + ("\n\nAttachments: " + ", ".join(names) if names else "")
    return {
        "_id": f"email:{mid}", "kind": "email", "msg": mid, "title": subject or "(no subject)",
        "text": _clean(body), "who": who, "sender": sender or "", "category": record.get("category", "other"),
        "received": int(received),
    }


def file_doc(ref: str, *, box_id: str, name: str, folder: str, mid: str, subject: str, text: str,
             who: str, sender: Optional[str], category: str, received: float) -> dict:
    """One filed file. Its text is the email it came with, so 'the Acme invoice' finds it."""
    body = f"{name}\nFiled in {folder}\nFrom the email: {_clean(subject, 500)}\n\n{text}"
    return {
        "_id": f"file:{ref}", "kind": "file", "msg": mid, "title": _clean(name, 500), "text": _clean(body),
        "who": who, "sender": sender or "", "category": category, "received": int(received),
        "filename": name, "folder": folder, "box_file_id": str(box_id),
    }
