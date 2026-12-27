"""The owner's library: the documents the owner keeps in Box under Unshakeable/Library.

The agent indexes them into its memory, so the owner can ask for them by email from
anywhere: `send me my CV`, `find the lease`. Every file is indexed by its name, its folder
and when it last changed. Plain-text files (.txt, .md, .csv) are indexed by what they say,
too, and so are PDF and Word files: their words are pulled out in a fresh Reader fork, which
holds no keys and is destroyed afterwards (`extract.py`). The Gate never parses a file itself.
The words are only indexed for the owner's own search; no model reads them.

Library files never enter the Gate's file records, which are what the policy and the
Planner see. So no action can name one, and nothing the Planner proposes can send one.
The only way out is the owner's own `send me`, answered to the owner's address alone.
"""

from __future__ import annotations

import base64
import datetime as dt
import re
import time
from typing import TYPE_CHECKING, Any, Mapping

if TYPE_CHECKING:  # pragma: no cover
    from .gate import Gate

FOLDER = "Library"
TEXT_TYPES = {".txt", ".md", ".csv"}
MAX_TEXT_BYTES = 1_000_000
READ_TYPES = {".pdf", ".docx"}  # opened in a Reader fork, never on the Gate
MAX_READ_BYTES = 10 * 1024 * 1024
MAX_FILES = 2000
MAX_DEPTH = 4
FIELDS = "id,name,type,sha1,size,modified_at"


def doc_id(box_id: str) -> str:
    return f"lib:{box_id}"


def _when(iso: Any) -> int:
    try:
        return int(dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return int(time.time())


def walk(box, folder_id: str, path: str, depth: int = 0) -> list[dict]:
    """Every file under a folder, with the path of the folder it sits in."""
    out: list[dict] = []
    for e in box.items(folder_id, fields=FIELDS):
        if len(out) >= MAX_FILES:
            break
        if e.get("type") == "file":
            out.append({**e, "path": path})
        elif e.get("type") == "folder" and depth < MAX_DEPTH:
            out += walk(box, e["id"], f"{path}/{e.get('name')}", depth + 1)
    return out[:MAX_FILES]


def document(f: Mapping[str, Any], content: str = "") -> dict:
    """The memory document for one library file. The name is also given as plain words, so
    "lease agreement" finds lease-agreement-2026.pdf."""
    name = str(f.get("name") or "")
    words = re.sub(r"[_\-.()\[\]]+", " ", name.rsplit(".", 1)[0]).strip()
    changed = _when(f.get("modified_at"))
    text = f"{name}\n{words}\nIn {f['path']}\nChanged {time.strftime('%d %b %Y', time.gmtime(changed))}"
    if content:
        text += "\n\nThe file says:\n" + content
    return {
        "_id": doc_id(str(f["id"])), "kind": "file", "source": "library", "title": name, "text": text,
        "who": "owner", "sender": "", "category": "library", "received": changed, "msg": "",
        "filename": name, "folder": f["path"], "box_file_id": str(f["id"]),
    }


def _content(gate: "Gate", f: Mapping[str, Any]) -> str:
    """The words in a file: read directly for plain text, in a Reader fork for PDF and Word.
    Nothing for any other kind, for one too big, or when reading fails."""
    name, size = str(f.get("name") or "").lower(), int(f.get("size") or 0)
    if any(name.endswith(t) for t in TEXT_TYPES):
        if size > MAX_TEXT_BYTES:
            return ""
        try:
            return gate.box.download(str(f["id"]), MAX_TEXT_BYTES).decode("utf-8")
        except UnicodeDecodeError:
            return ""
    if not any(name.endswith(t) for t in READ_TYPES) or size > MAX_READ_BYTES or gate.extract is None:
        return ""
    try:
        data = gate.box.download(str(f["id"]), MAX_READ_BYTES)
        out = gate.extract(str(f["id"]), base64.b64encode(data).decode("ascii"))
        return str(out.get("text") or "")
    except Exception as e:  # noqa: BLE001 - a file that can't be read is still indexed by its name
        gate.audit.append("library_read_failed", file=f"lib:{f['id']}", error=f"{type(e).__name__}: {str(e)[:160]}")
        return ""


def sync(gate: "Gate", force: bool = False) -> dict:
    """Bring memory up to date with the Library folder: index new and changed files, forget
    removed ones. Memory is written before the Gate's records, so a failed run is redone
    in full next time."""
    if gate.memory is None:
        return {"library": "no Pinecone connector"}
    root = gate.box.ensure_path(gate.cfg.box_root, [FOLDER], sealed=True)
    files = walk(gate.box, root, f"Unshakeable/{FOLDER}")
    known = {r["box_id"]: r for r in gate.store.library()}
    changed = [f for f in files if force or _differs(known.get(str(f["id"])), f)]
    present = {str(f["id"]) for f in files}
    removed = [b for b in known if b not in present]
    docs = [document(f, _content(gate, f)) for f in changed]
    if docs:
        gate.memory.put(docs)
    if removed:
        gate.memory.forget(doc_id(b) for b in removed)
    gate.store.library_put(changed)
    gate.store.library_drop(removed)
    new = sum(1 for f in changed if str(f["id"]) not in known)
    if changed or removed:
        gate.audit.append("library_synced", new=new, updated=len(changed) - new, removed=len(removed), files=len(files))
    return {"files": len(files), "new": new, "updated": len(changed) - new, "removed": len(removed)}


def _differs(row, f: Mapping[str, Any]) -> bool:
    return row is None or (row["sha1"], row["name"], row["path"]) != (f.get("sha1"), f.get("name"), f["path"])
