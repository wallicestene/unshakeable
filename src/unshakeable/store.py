"""The Gate's own records, in SQLite on the Gate Sprite's disk.

Raw mail is kept exactly as AgentMail returned it, for the owner's dashboard and for
audits. No model ever reads it from here. Everything else is ids, labels and the
results of decisions.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Optional

from .labels import TRUSTED_SOURCES, Label
from .policy import UNKNOWN_SENDER, Context, File, Folder, Message

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
  num INTEGER PRIMARY KEY AUTOINCREMENT,
  agentmail_id TEXT UNIQUE NOT NULL,
  received_at REAL NOT NULL,
  raw TEXT NOT NULL,
  sender TEXT, authenticated INTEGER, contact TEXT, sender_reason TEXT,
  attachments INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'new',
  attempts INTEGER NOT NULL DEFAULT 0,
  record TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS contacts (id TEXT PRIMARY KEY, address TEXT UNIQUE NOT NULL, name TEXT);
CREATE TABLE IF NOT EXISTS folders (
  num INTEGER PRIMARY KEY AUTOINCREMENT, box_id TEXT UNIQUE NOT NULL, path TEXT NOT NULL, in_inbox INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
  num INTEGER PRIMARY KEY AUTOINCREMENT, box_id TEXT UNIQUE NOT NULL, name TEXT NOT NULL, folder TEXT NOT NULL,
  sources TEXT NOT NULL, readers TEXT, msg TEXT, attachment INTEGER,
  UNIQUE (msg, attachment)
);
CREATE TABLE IF NOT EXISTS actions (
  num INTEGER PRIMARY KEY AUTOINCREMENT, msg TEXT, trigger TEXT, action TEXT NOT NULL,
  verdict TEXT NOT NULL, rule TEXT NOT NULL, reason TEXT NOT NULL,
  status TEXT NOT NULL, result TEXT, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
  action INTEGER PRIMARY KEY, text TEXT NOT NULL, flags TEXT NOT NULL, error TEXT, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS library (
  box_id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL, sha1 TEXT, size INTEGER,
  modified TEXT, indexed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS spend (day TEXT PRIMARY KEY, usd REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS notifications (
  num INTEGER PRIMARY KEY AUTOINCREMENT, msg TEXT, created_at REAL NOT NULL, seen INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outbox (
  box_id TEXT NOT NULL, sha1 TEXT NOT NULL, contact TEXT NOT NULL, address TEXT NOT NULL, name TEXT NOT NULL,
  size INTEGER, status TEXT NOT NULL, detail TEXT, at REAL NOT NULL, PRIMARY KEY (box_id, sha1)
);
CREATE TABLE IF NOT EXISTS warned (key TEXT PRIMARY KEY, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS cards (
  num INTEGER PRIMARY KEY, box_id TEXT UNIQUE NOT NULL, sha1 TEXT NOT NULL, made_at REAL NOT NULL,
  decided TEXT, decided_at REAL
);
"""


def _mid(num: int) -> str:
    return f"m{num}"


def _num(ref: str, prefix: str) -> int:
    if not ref.startswith(prefix) or not ref[1:].isdigit():
        raise KeyError(ref)
    return int(ref[1:])


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, isolation_level=None)  # autocommit; each write is its own transaction
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        if "sha256" not in {r[1] for r in self.db.execute("PRAGMA table_info(files)")}:
            self.db.execute("ALTER TABLE files ADD COLUMN sha256 TEXT")  # added Dec 26; older stores lack it

    # ---- messages ----------------------------------------------------------------

    def add_message(self, agentmail_id: str, raw: dict) -> tuple[str, bool]:
        """Store a message once. Returns (msg id, is_new)."""
        row = self.db.execute("SELECT num FROM messages WHERE agentmail_id = ?", (agentmail_id,)).fetchone()
        if row:
            return _mid(row["num"]), False
        cur = self.db.execute(
            "INSERT INTO messages (agentmail_id, received_at, raw, attachments) VALUES (?, ?, ?, ?)",
            (agentmail_id, time.time(), json.dumps(raw), len(raw.get("attachments") or [])),
        )
        return _mid(cur.lastrowid), True

    def count_received(self, since: float, sender: Optional[str] = None) -> int:
        """Messages stored since `since` (a Unix time), from one sender or from everyone."""
        if sender is None:
            return self.db.execute("SELECT COUNT(*) FROM messages WHERE received_at >= ?", (since,)).fetchone()[0]
        return self.db.execute("SELECT COUNT(*) FROM messages WHERE received_at >= ? AND sender = ?", (since, sender)).fetchone()[0]

    def set_sender(self, mid: str, address: Optional[str], authenticated: bool, contact: Optional[str], reason: str) -> None:
        self.db.execute(
            "UPDATE messages SET sender = ?, authenticated = ?, contact = ?, sender_reason = ? WHERE num = ?",
            (address, int(authenticated), contact, reason, _num(mid, "m")),
        )

    def set_status(self, mid: str, status: str, *, record: Optional[dict] = None, error: Optional[str] = None) -> None:
        sets, args = ["status = ?"], [status]
        if record is not None:
            sets.append("record = ?"), args.append(json.dumps(record))
        if error is not None:
            sets.append("error = ?"), args.append(error[:500])
        if status == "failed":
            sets.append("attempts = attempts + 1")
        args.append(_num(mid, "m"))
        self.db.execute(f"UPDATE messages SET {', '.join(sets)} WHERE num = ?", args)

    def message(self, mid: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM messages WHERE num = ?", (_num(mid, "m"),)).fetchone()
        if row is None:
            raise KeyError(mid)
        return row

    def raw(self, mid: str) -> dict:
        return json.loads(self.message(mid)["raw"])

    # ---- contacts, folders, files ---------------------------------------------------

    def set_contacts(self, contacts: dict[str, str]) -> None:
        self.db.execute("DELETE FROM contacts")
        for cid, addr in contacts.items():
            _num(cid, "c")
            self.db.execute("INSERT INTO contacts (id, address) VALUES (?, ?)", (cid, addr.strip().lower()))

    def contacts(self) -> dict[str, str]:
        return {r["id"]: r["address"] for r in self.db.execute("SELECT id, address FROM contacts")}

    def folder(self, box_id: str, path: str, in_inbox: bool) -> str:
        row = self.db.execute("SELECT num FROM folders WHERE box_id = ?", (box_id,)).fetchone()
        if row:
            return f"d{row['num']}"
        cur = self.db.execute("INSERT INTO folders (box_id, path, in_inbox) VALUES (?, ?, ?)", (box_id, path, int(in_inbox)))
        return f"d{cur.lastrowid}"

    def folder_box_id(self, fid: str) -> str:
        row = self.db.execute("SELECT box_id FROM folders WHERE num = ?", (_num(fid, "d"),)).fetchone()
        if row is None:
            raise KeyError(fid)
        return row["box_id"]

    def filed(self, mid: str, attachment: int) -> Optional[str]:
        row = self.db.execute("SELECT num FROM files WHERE msg = ? AND attachment = ?", (mid, attachment)).fetchone()
        return f"f{row['num']}" if row else None

    def add_file(self, box_id: str, name: str, folder: str, label: Label, msg: Optional[str] = None,
                 attachment: Optional[int] = None, sha256: Optional[str] = None) -> str:
        cur = self.db.execute(
            "INSERT INTO files (box_id, name, folder, sources, readers, msg, attachment, sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (box_id, name, folder, json.dumps(sorted(label.sources)),
             None if label.readers is None else json.dumps(sorted(label.readers)), msg, attachment, sha256),
        )
        return f"f{cur.lastrowid}"

    def copy_from_same_sender(self, sha256: str, folder: str, sender: str) -> Optional[str]:
        """A file with these exact bytes, already filed in this folder from an earlier email by
        the same authenticated sender. Only the same sender counts: a match across senders
        would let someone test whether the owner holds a file they guessed."""
        row = self.db.execute(
            "SELECT f.num FROM files f JOIN messages m ON m.num = CAST(substr(f.msg, 2) AS INTEGER) "
            "WHERE f.sha256 = ? AND f.folder = ? AND m.sender = ? AND m.authenticated = 1 ORDER BY f.num LIMIT 1",
            (sha256, folder, sender)).fetchone()
        return f"f{row['num']}" if row else None

    # ---- the owner's library (never part of the policy's context) ----------------

    def library(self) -> list[sqlite3.Row]:
        return list(self.db.execute("SELECT * FROM library ORDER BY path, name"))

    def library_put(self, files: list[dict]) -> None:
        now = time.time()
        for f in files:
            self.db.execute(
                "INSERT INTO library (box_id, name, path, sha1, size, modified, indexed_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(box_id) DO UPDATE SET name = excluded.name, path = excluded.path, sha1 = excluded.sha1, "
                "size = excluded.size, modified = excluded.modified, indexed_at = excluded.indexed_at",
                (str(f["id"]), f.get("name") or "", f["path"], f.get("sha1"), int(f.get("size") or 0), f.get("modified_at"), now))

    def library_drop(self, box_ids) -> None:
        for b in box_ids:
            self.db.execute("DELETE FROM library WHERE box_id = ?", (str(b),))

    def drop_file(self, ref: str) -> None:
        self.db.execute("DELETE FROM files WHERE num = ?", (_num(ref, "f"),))

    def set_file_name(self, ref: str, name: str) -> None:
        self.db.execute("UPDATE files SET name = ? WHERE num = ?", (name, _num(ref, "f")))

    def set_file_hash(self, ref: str, sha256: str) -> None:
        self.db.execute("UPDATE files SET sha256 = ? WHERE num = ?", (sha256, _num(ref, "f")))

    def files_for(self, contact_id: str) -> list[dict]:
        """Files the owner put in Box that this contact may receive, by id and the owner's name for them.

        Files that came in by mail are left out: their names were written by a sender."""
        out = []
        for r in self.db.execute("SELECT num, name, sources, readers FROM files ORDER BY num"):
            sources = set(json.loads(r["sources"]))
            readers = None if r["readers"] is None else set(json.loads(r["readers"]))
            if sources <= TRUSTED_SOURCES and readers is not None and f"contact:{contact_id}" in readers:
                out.append({"file": f"f{r['num']}", "name": r["name"]})
        return out

    def file_row(self, ref: str) -> Optional[sqlite3.Row]:
        return self.db.execute("SELECT * FROM files WHERE num = ?", (_num(ref, "f"),)).fetchone()

    # ---- decisions ------------------------------------------------------------------

    def add_action(self, msg: Optional[str], trigger: Optional[str], action: dict, verdict: str, rule: str, reason: str, status: str) -> int:
        cur = self.db.execute(
            "INSERT INTO actions (msg, trigger, action, verdict, rule, reason, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (msg, trigger, json.dumps(action), verdict, rule, reason, status, time.time()),
        )
        return cur.lastrowid

    def finish_action(self, num: int, status: str, result: Any = None) -> None:
        self.db.execute("UPDATE actions SET status = ?, result = ? WHERE num = ?", (status, json.dumps(result), num))

    def action(self, num: int) -> Optional[sqlite3.Row]:
        return self.db.execute("SELECT * FROM actions WHERE num = ?", (num,)).fetchone()

    def actions(self, msg: Optional[str] = None) -> list[sqlite3.Row]:
        if msg is None:
            return list(self.db.execute("SELECT * FROM actions ORDER BY num"))
        return list(self.db.execute("SELECT * FROM actions WHERE msg = ? ORDER BY num", (msg,)))

    def set_draft(self, num: int, text: str, flags: list, error: Optional[str] = None) -> None:
        self.db.execute("INSERT OR REPLACE INTO drafts (action, text, flags, error, created_at) VALUES (?, ?, ?, ?, ?)",
                        (num, text, json.dumps(flags), error, time.time()))

    def draft(self, num: int) -> Optional[sqlite3.Row]:
        return self.db.execute("SELECT * FROM drafts WHERE action = ?", (num,)).fetchone()

    # ---- spending ---------------------------------------------------------------------

    @staticmethod
    def today() -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def add_spend(self, usd: Any, day: Optional[str] = None) -> None:
        """Add model spending (USD, as the calls reported it) to a UTC day."""
        try:
            usd = float(usd or 0)
        except (TypeError, ValueError):
            return
        if usd > 0:
            self.db.execute("INSERT INTO spend (day, usd) VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET usd = usd + excluded.usd",
                            (day or self.today(), usd))

    def spend(self, day: Optional[str] = None) -> float:
        row = self.db.execute("SELECT usd FROM spend WHERE day = ?", (day or self.today(),)).fetchone()
        return float(row["usd"]) if row else 0.0

    # ---- the owner's Outbox ---------------------------------------------------------

    def outbox_row(self, box_id: str, sha1: str) -> Optional[sqlite3.Row]:
        return self.db.execute("SELECT * FROM outbox WHERE box_id = ? AND sha1 = ?", (str(box_id), sha1)).fetchone()

    def outbox_put(self, box_id: str, sha1: str, contact: str, address: str, name: str, size: int,
                   status: str, detail: Optional[str] = None, at: Optional[float] = None) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO outbox (box_id, sha1, contact, address, name, size, status, detail, at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (str(box_id), sha1, contact, address, name, size, status, detail, at or time.time()))

    def outbox_sent(self, since: float, contact: Optional[str] = None) -> list[sqlite3.Row]:
        q, args = "SELECT * FROM outbox WHERE status = 'sent' AND at >= ?", [since]
        if contact is not None:
            q, args = q + " AND contact = ?", args + [contact]
        return list(self.db.execute(q + " ORDER BY at", args))

    # ---- cards: held actions shown in the owner's Box (cards.py) ----

    def card(self, num: int) -> Optional[sqlite3.Row]:
        return self.db.execute("SELECT * FROM cards WHERE num = ?", (num,)).fetchone()

    def card_by_box(self, box_id: str) -> Optional[sqlite3.Row]:
        return self.db.execute("SELECT * FROM cards WHERE box_id = ?", (str(box_id),)).fetchone()

    def card_put(self, num: int, box_id: str, sha1: str, at: Optional[float] = None) -> None:
        self.db.execute("INSERT INTO cards (num, box_id, sha1, made_at) VALUES (?, ?, ?, ?)",
                        (num, str(box_id), sha1, at or time.time()))

    def card_decided(self, num: int, how: str, at: Optional[float] = None) -> None:
        self.db.execute("UPDATE cards SET decided = ?, decided_at = ? WHERE num = ? AND decided IS NULL",
                        (how, at or time.time(), num))

    def cards(self, made_since: float = 0.0) -> list[sqlite3.Row]:
        return list(self.db.execute("SELECT * FROM cards WHERE made_at >= ? ORDER BY num", (made_since,)))

    def warn_once(self, key: str) -> bool:
        """True the first time a key is seen, so one problem is told to the owner once."""
        return self.db.execute("INSERT OR IGNORE INTO warned (key, at) VALUES (?, ?)", (key, time.time())).rowcount == 1

    def notify(self, msg: Optional[str]) -> int:
        return self.db.execute("INSERT INTO notifications (msg, created_at) VALUES (?, ?)", (msg, time.time())).lastrowid

    def notifications(self) -> list[sqlite3.Row]:
        return list(self.db.execute("SELECT * FROM notifications ORDER BY num"))

    # ---- the policy's view ----------------------------------------------------------

    def context(self) -> Context:
        messages = {}
        for r in self.db.execute("SELECT num, sender, contact, attachments, authenticated FROM messages"):
            mid = _mid(r["num"])
            messages[mid] = Message(mid, r["sender"] or UNKNOWN_SENDER, r["contact"], r["attachments"], bool(r["authenticated"]))
        files = {}
        for r in self.db.execute("SELECT * FROM files"):
            readers = None if r["readers"] is None else frozenset(json.loads(r["readers"]))
            files[f"f{r['num']}"] = File(f"f{r['num']}", r["name"], r["folder"], Label(frozenset(json.loads(r["sources"])), readers))
        folders = {f"d{r['num']}": Folder(f"d{r['num']}", r["path"], bool(r["in_inbox"])) for r in self.db.execute("SELECT * FROM folders")}
        return Context(self.contacts(), messages, files, folders)
