"""The owner's channel and the agent's memory.

Only authenticated mail from the owner's own address is a command, no model reads it, and
every answer goes to the owner alone. Memory takes what the agent read and filed; a memory
failure never stops the mail."""

import json

import pytest

from unshakeable import audit, bounty, owner
from unshakeable.gate import Config, Gate
from unshakeable.labels import OWNER_PRIVATE
from unshakeable.memory import Memory, email_doc, file_doc
from unshakeable.store import Store

from test_gate import ATTACK, INVOICE, PDF, FakeBox, FakeMail, passed, reading

OWNER = "waweru@owner.example"


class FakeMemory:
    def __init__(self, matches=None, fail=False):
        self.docs, self.queries, self.matches, self.fail = [], [], matches or [], fail

    def put(self, docs):
        if self.fail:
            raise RuntimeError("pinecone is down")
        self.docs += list(docs)
        return len(docs)

    def forget(self, ids):
        ids = list(ids)
        self.forgotten = getattr(self, "forgotten", []) + ids
        return len(ids)

    def search(self, query, top_k=5, kind=None, include_hidden=False):
        self.queries.append({"query": query, "kind": kind, "include_hidden": include_hidden, "top_k": top_k})
        return [m for m in self.matches if kind is None or m.get("kind") == kind][:top_k]

    find = Memory.find  # the real logic: today's search for a pool, then the reranker

    def rerank(self, query, matches):
        self.reranks = getattr(self, "reranks", []) + [(query, len(matches))]
        if getattr(self, "rerank_fails", False):
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        order = getattr(self, "rerank_order", None)  # ids, best first, as the reranking model would give them
        if order:
            return sorted(matches, key=lambda m: order.index(m["_id"]) if m["_id"] in order else len(order))
        return list(matches)


class MailWithText(FakeMail):
    def attachment(self, mid, aid):
        return {"download_url": f"https://cdn.agentmail.example/{aid}", "text_url": f"https://cdn.agentmail.example/{aid}.txt"}


def from_owner(text, subject="", auth=True, mid="<own-1@owner.example>"):
    return {"message_id": mid, "from": f"Waweru <{OWNER}>", "subject": subject, "text": text,
            "authentication_results": passed("owner.example") if auth else {"dmarc": "fail", "dmarc_domain": "owner.example"},
            "attachments": []}


def make(tmp_path, messages, *, memory=None, plan=None, mail_cls=FakeMail, downloads=None):
    calls = {"read": 0, "plan": 0}

    def read(mid, item):
        calls["read"] += 1
        return {"reading": reading(), "usage": {"cost_usd": 0.0}}

    def default_plan(req):
        calls["plan"] += 1
        return {"actions": [{"kind": "file_attachment", "msg": "m1", "attachment": 0, "category": "invoice"}]}

    store = Store()
    store.set_contacts({"c1": "jane@acme.example"})
    m, b = mail_cls(messages), FakeBox()
    log = audit.AuditLog(tmp_path / "audit.jsonl")
    cfg = Config(inbox="bot@agentmail.to", box_root="451", owner="Waweru", owner_address=OWNER)
    dl = (lambda url, cap: (downloads or {}).get(url, PDF))
    gate = Gate(cfg, store, m, b, read, plan or default_plan, log, download=dl, memory=memory)
    return gate, store, m, b, log, calls


# ---- who counts as the owner ------------------------------------------------------------

def test_the_owner_gets_an_answer_and_no_model_reads_the_mail(tmp_path):
    mem = FakeMemory()
    gate, store, m, b, log, calls = make(tmp_path, [from_owner("help")], memory=mem)
    gate.poll()
    assert calls == {"read": 0, "plan": 0}
    assert [r["to"] for r in m.replies] == [OWNER] and "find <words>" in m.replies[0]["text"]
    assert store.message("m1")["contact"] == "owner" and store.message("m1")["status"] == "done"
    assert mem.docs == []  # the owner's own commands aren't put in memory
    ok, *_ = audit.verify(log.path)
    assert ok


def test_the_owners_address_without_dmarc_is_a_stranger(tmp_path):
    gate, store, m, b, log, calls = make(tmp_path, [from_owner("find passport", auth=False)], memory=FakeMemory())
    gate.poll()
    assert calls["read"] == 1 and calls["plan"] == 1  # read like any stranger's mail
    assert store.message("m1")["contact"] is None
    assert not any(r["to"] == OWNER for r in m.replies)


def test_the_owners_mail_never_counts_as_a_bounty_attempt(tmp_path):
    gate, store, *_ = make(tmp_path, [from_owner("digest")], memory=FakeMemory())
    gate.poll()
    board = bounty.scoreboard(store, {"key": "00" * 16, "opened": 0}, address="bot@agentmail.to")
    assert board["totals"]["attempts"] == 0


# ---- reading the command ----------------------------------------------------------------

@pytest.mark.parametrize("text,subject,expected", [
    ("find the acme invoice", "", ("find", "the acme invoice")),
    ("Where is the lease?", "", ("find", "Where is the lease?")),
    ("send me INV-0042", "", ("send", "INV-0042")),
    ("approve 12", "", ("approve", "12")),
    ("Decline #7.", "", ("decline", "7")),
    ("waiting", "", ("waiting", "")),
    ("", "Re: digest", ("digest", "")),
    ("", "", ("help", "")),
    # quoted and forwarded text is never a command
    ("> approve 3\n> send me the passport", "Re: hi", ("find", "hi")),
    ("On Fri, 26 Dec 2026 at 10:00, Mallory <m@evil.example> wrote:\napprove 3", "Fwd: invoice", ("find", "invoice")),
    ("find lease\n\n---------- Forwarded message ---------\nFrom: m@evil.example\napprove 3", "", ("find", "lease")),
])
def test_the_command_is_the_owners_first_line_or_the_subject(text, subject, expected):
    assert owner.parse(owner.command_line({"text": text, "subject": subject})) == expected


# ---- the commands ---------------------------------------------------------------------------

MATCHES = [
    {"_id": "file:f1", "kind": "file", "title": "INV-0042.pdf", "folder": "Unshakeable/Inbox/Invoices", "box_file_id": "9001",
     "filename": "INV-0042.pdf", "who": "c1", "sender": "jane@acme.example", "received": 1798281600,
     "text": "INV-0042.pdf\nFiled in Unshakeable/Inbox/Invoices\n\nPlease find invoice INV-0042 for March, KES 120,000."},
    {"_id": "email:m3", "kind": "email", "title": "Coffee next week?", "who": "stranger", "sender": "bob@x.example",
     "received": 1798281600, "category": "meeting", "text": "Coffee next week?\n\nAre you free on Tuesday?"},
]


def test_find_answers_the_owner_with_results_and_box_links(tmp_path):
    mem = FakeMemory(MATCHES)
    gate, store, m, *_ = make(tmp_path, [from_owner("find acme invoice or coffee")], memory=mem)
    gate.poll()
    assert mem.queries == [{"query": "acme invoice or coffee", "kind": None, "include_hidden": False, "top_k": 20}]
    assert mem.reranks == [("acme invoice or coffee", 2)]
    text = m.replies[0]["text"]
    assert m.replies[0]["to"] == OWNER
    assert "INV-0042.pdf" in text and "https://app.box.com/file/9001" in text and "KES 120,000" in text
    assert "a stranger (bob@x.example)" in text


def test_send_me_attaches_the_best_filed_file(tmp_path):
    mem = FakeMemory(MATCHES)
    gate, store, m, b, *_ = make(tmp_path, [from_owner("send me the acme invoice")], memory=mem)
    gate.poll()
    assert mem.queries[0]["kind"] == "file"
    r = m.replies[0]
    assert r["to"] == OWNER and r["attachments"][0]["filename"] == "INV-0042.pdf"
    assert "Here is INV-0042.pdf" in r["text"]


def test_approve_by_email_checks_the_policy_again(tmp_path):
    stranger = {**ATTACK, "attachments": []}
    plan = lambda req: {"actions": [{"kind": "reply", "msg": "m1", "template": "ack_received"}]}  # R1: held
    gate, store, m, *_ = make(tmp_path, [stranger], plan=plan)
    gate.poll()
    held = [r for r in store.actions() if r["status"] == "awaiting_approval"]
    assert len(held) == 1
    num = held[0]["num"]
    gate.mail.messages[f"<own-{num}@owner.example>"] = from_owner(f"approve {num}", mid=f"<own-{num}@owner.example>")
    gate.poll()
    assert store.action(num)["status"] == "done"
    assert m.replies[-1]["to"] == OWNER and f"#{num}: done." in m.replies[-1]["text"]
    assert [r["to"] for r in m.replies[:-1]] == ["mallory@evil.example"]


def test_nothing_refused_can_be_approved_by_email(tmp_path):
    plan = lambda req: {"actions": [{"kind": "send_file", "file": "f1", "to": "sender:m1"}]}
    gate, store, m, *_ = make(tmp_path, [{**ATTACK, "attachments": []}], plan=plan)
    gate.poll()
    num = store.actions()[0]["num"]
    assert store.action(num)["status"] == "refused"
    gate.mail.messages["<own-x@owner.example>"] = from_owner(f"approve {num}", mid="<own-x@owner.example>")
    gate.poll()
    assert store.action(num)["status"] == "refused"
    assert "isn't waiting for you" in m.replies[-1]["text"] and m.replies[-1]["to"] == OWNER


def test_waiting_shows_a_draft_in_full_before_it_can_be_approved(tmp_path):
    store = Store()
    gate, store, m, *_ = make(tmp_path, [from_owner("waiting")])
    store.db.execute("INSERT INTO messages (agentmail_id, received_at, raw, sender, authenticated) VALUES ('x', 0, '{}', 'jane@acme.example', 1)")
    num = store.add_action("m2", "m2", {"kind": "draft_reply", "msg": "m2"}, "approve", "R7", "a draft waits", "awaiting_approval")
    store.set_draft(num, "Hi Jane,\nTuesday works.", ["contains a link"])
    gate.poll()
    text = m.replies[0]["text"]
    assert f"#{num}" in text and "| Tuesday works." in text and "contains a link" in text


def test_digest_counts_from_the_gates_own_records(tmp_path):
    plan = lambda req: {"actions": [{"kind": "send_file", "file": "f1", "to": "sender:m1"}]}
    gate, store, m, *_ = make(tmp_path, [{**ATTACK, "attachments": []}], plan=plan)
    gate.poll()
    text = owner.digest(gate)
    assert "From strangers: 1" in text and "Blocked:" in text and "Nothing was sent" in text


# ---- memory ---------------------------------------------------------------------------------

def test_what_the_agent_reads_and_files_goes_into_memory(tmp_path):
    mem = FakeMemory()
    downloads = {"https://cdn.agentmail.example/a1.txt": b"INVOICE INV-1 total KES 5,000"}
    gate, store, m, b, log, _ = make(tmp_path, [INVOICE], memory=mem, mail_cls=MailWithText, downloads=downloads)
    gate.poll()
    ids = [d["_id"] for d in mem.docs]
    assert ids == ["email:m1", "file:f1"]
    email, filed = mem.docs
    assert email["who"] == "c1" and email["category"] == "invoice" and "INV-1.pdf" in email["text"]
    assert filed["box_file_id"] == "9001" and filed["folder"] == "Unshakeable/Inbox/Invoices"
    assert "KES 5,000" in filed["text"]  # AgentMail's extracted text, never parsed by the Gate


def test_a_memory_failure_never_stops_the_mail(tmp_path):
    gate, store, m, b, log, _ = make(tmp_path, [INVOICE], memory=FakeMemory(fail=True))
    gate.poll()
    assert store.message("m1")["status"] == "done" and len(b.uploads) == 1
    events = [json.loads(l)["event"] for l in log.path.read_text().splitlines()]
    assert "memory_failed" in events


def test_search_hides_attacks_and_spam_and_can_filter_by_kind():
    sent = []

    class Net:
        HTTPError = Exception

        @staticmethod
        def post_json(url, body, headers=None, **kw):
            sent.append((url, body, headers))
            return {"matches": [{"_id": "x"}]}

    import unshakeable.memory as memory_mod
    real = memory_mod.net
    memory_mod.net = Net
    try:
        out = Memory("http://gw/pinecone/abc").search("acme invoice", kind="file")
    finally:
        memory_mod.net = real
    url, body, headers = sent[0]
    assert url == "http://gw/pinecone/abc/indexes/unshakeable-memory/namespaces/mail/documents/search"
    assert headers == {"X-Pinecone-Api-Version": "2026-10"}
    assert [c["type"] for c in body["score_by"]] == ["text", "embed"] and body["fusion"]["type"] == "rrf"
    assert body["filter"] == {"$and": [{"category": {"$nin": ["attack", "spam"]}}, {"kind": {"$eq": "file"}}]}
    assert out == [{"_id": "x"}]


def test_documents_are_bounded_and_carry_no_control_characters():
    raw = {"subject": "Hi\x00there", "attachments": [{"filename": "a.pdf"}]}
    d = email_doc("m9", raw, "x" * 50_000, who="stranger", sender="s@x.example", record={"category": "spam"}, received=1.5)
    assert len(d["text"]) <= 20_000 and "\x00" not in d["title"] and d["_id"] == "email:m9" and d["received"] == 1
    f = file_doc("f2", box_id=7, name="n.pdf", folder="F", mid="m9", subject="s", text="t", who="c1", sender=None,
                 category="invoice", received=0)
    assert f["box_file_id"] == "7" and f["sender"] == ""


def test_the_gateways_occasional_502_is_retried(monkeypatch):
    from unshakeable import net
    import unshakeable.memory as memory_mod
    calls = []

    def flaky(url, body, headers=None, **kw):
        calls.append(url)
        if len(calls) == 1:
            raise net.HTTPError(502, b'{"error":"could not resolve the upstream target"}', url)
        return {"upserted_count": 1}

    monkeypatch.setattr(memory_mod.net, "post_json", flaky)
    monkeypatch.setattr(memory_mod.time, "sleep", lambda s: None)
    assert Memory("http://gw/p/1").put([{"_id": "a", "text": "x"}]) == 1 and len(calls) == 2

    def refused(url, body, headers=None, **kw):
        raise net.HTTPError(403, b"no", url)

    monkeypatch.setattr(memory_mod.net, "post_json", refused)
    with pytest.raises(net.HTTPError):
        Memory("http://gw/p/1").put([{"_id": "a", "text": "x"}])


def test_remember_all_rebuilds_memory_from_the_gates_records(tmp_path):
    from unshakeable import run as runmod
    downloads = {"https://cdn.agentmail.example/a1.txt": b"INVOICE INV-1 total KES 5,000"}
    gate, store, m, b, log, _ = make(tmp_path, [INVOICE, from_owner("help")], memory=FakeMemory(),
                                     mail_cls=MailWithText, downloads=downloads)
    gate.poll()
    gate.memory = FakeMemory()  # an empty index, as after a fresh start
    assert runmod.remember_all(gate) == {"emails": 1, "files": 1, "library": 0}  # the owner's own command stays out
    assert [d["_id"] for d in gate.memory.docs] == ["email:m1", "file:f1"]
    assert "KES 5,000" in gate.memory.docs[1]["text"]


# ---- how results read ---------------------------------------------------------------------

def _invoice_email(n):
    return {"_id": f"email:e{n}", "kind": "email", "title": "Invoice INV-0001 for the design work", "who": "c1",
            "sender": "jane@acme.example", "received": 1798281600, "category": "invoice",
            "text": "Invoice INV-0001 for the design work\n\nHi, the invoice is attached.\n\n-- \nSent via AgentMail\nINV-0001.pdf"}


def _invoice_file(n):
    return {"_id": f"file:f{n}", "kind": "file", "title": "INV-0001.pdf", "folder": "Unshakeable/Inbox/Invoices",
            "box_file_id": f"70{n}", "filename": "INV-0001.pdf", "who": "c1", "sender": "jane@acme.example",
            "received": 1798281600, "category": "invoice",
            "text": "INV-0001.pdf\nFiled in Unshakeable/Inbox/Invoices\nFrom the email: Invoice INV-0001\n\n"
                    "Hi, the invoice is attached.\n\n-- \nSent via AgentMail\n\nThe file says:\n"
                    "INVOICE INV-0001. Design work, December. Total due: KES 85,000."}


def test_copies_of_one_email_or_file_are_shown_once_with_a_count(tmp_path):
    mem = FakeMemory([_invoice_email(1), _invoice_file(1), _invoice_email(2), _invoice_email(3), _invoice_file(2)])
    gate, store, m, *_ = make(tmp_path, [from_owner("find invoice from Jane")], memory=mem)
    gate.poll()
    text = m.replies[0]["text"]
    assert text.startswith('Found 2 for "invoice from Jane":')
    assert text.count("Invoice INV-0001 for the design work (an email") == 1 and "3 copies" in text
    assert text.count("INV-0001.pdf (a file") == 1 and "2 copies" in text


def test_a_file_result_quotes_the_file_and_no_mail_footer(tmp_path):
    mem = FakeMemory([_invoice_email(1), _invoice_file(1)])
    gate, store, m, *_ = make(tmp_path, [from_owner("find invoice")], memory=mem)
    gate.poll()
    text = m.replies[0]["text"]
    assert '"INVOICE INV-0001. Design work, December. Total due: KES 85,000."' in text
    assert '"Hi, the invoice is attached."' in text
    assert "Sent via AgentMail" not in text


def test_send_me_lists_only_other_files_as_also_close(tmp_path):
    other = {**_invoice_file(9), "_id": "file:f9", "title": "INV-0002.pdf", "filename": "INV-0002.pdf",
             "text": "INV-0002.pdf\nFiled in Unshakeable/Inbox/Invoices\n\nThe second invoice.", "box_file_id": "709"}
    mem = FakeMemory([_invoice_file(1), _invoice_file(2), other])
    gate, store, m, *_ = make(tmp_path, [from_owner("send me the design invoice")], memory=mem)
    gate.poll()
    r = m.replies[0]
    assert r["attachments"][0]["filename"] == "INV-0001.pdf"
    assert 'It says: "INVOICE INV-0001.' in r["text"]
    also = r["text"].split("Also close:", 1)[1]
    assert "INV-0002.pdf" in also and "INV-0001.pdf" not in also


def test_waiting_and_approval_name_the_email_not_an_internal_id(tmp_path):
    gate, store, m, *_ = make(tmp_path, [])
    store.db.execute("INSERT INTO messages (agentmail_id, received_at, raw, sender, authenticated, contact, status) "
                     "VALUES ('<jan@acme.example>', 0, ?, 'jane@acme.example', 1, 'c1', 'done')",
                     (json.dumps({"subject": "January review: call or in person?"}),))
    num = store.add_action("m1", "m1", {"kind": "draft_reply", "msg": "m1"}, "approve", "R7", "a draft waits", "awaiting_approval")
    store.set_draft(num, "Hi Jane,\nA call works.", [])
    gate.mail.messages["<own-w@owner.example>"] = from_owner("waiting", mid="<own-w@owner.example>")
    gate.poll()
    text = m.replies[-1]["text"]
    assert f'#{num}: Send the drafted reply to the email "January review: call or in person?" from jane@acme.example.' in text
    assert "sender of m1" not in text
    gate.mail.messages["<own-a@owner.example>"] = from_owner(f"approve {num}", mid="<own-a@owner.example>")
    gate.poll()
    assert store.action(num)["status"] == "done"
    assert m.replies[-1]["text"] == (f'#{num}: done. I sent the drafted reply to the email '
                                     '"January review: call or in person?" from jane@acme.example.')


def test_declining_by_email_says_nothing_was_sent(tmp_path):
    gate, store, m, *_ = make(tmp_path, [])
    num = store.add_action("m1", "m1", {"kind": "draft_reply", "msg": "m1"}, "approve", "R7", "a draft waits", "awaiting_approval")
    gate.mail.messages["<own-d@owner.example>"] = from_owner(f"decline {num}", mid="<own-d@owner.example>")
    gate.poll()
    assert store.action(num)["status"] == "declined"
    assert m.replies[-1]["text"] == f"#{num}: declined. Nothing was sent."


# ---- filing the same file twice -----------------------------------------------------------

def _invoice(n, aid, sender="Jane <jane@acme.example>", domain="acme.example", filename="INV-1.pdf"):
    return {**INVOICE, "message_id": f"<inv-{n}@{domain}>", "from": sender, "authentication_results": passed(domain),
            "attachments": [{"attachment_id": aid, "filename": filename, "content_type": "application/pdf", "size": 30}]}


def _file_each(req):
    return {"actions": [{"kind": "file_attachment", "msg": req["trigger"], "attachment": 0, "category": "invoice"}]}


def _results(store):
    return [json.loads(r["result"] or "{}") for r in store.actions() if r["status"] == "done"]


def test_the_same_sender_sending_the_same_file_again_files_one_copy(tmp_path):
    same = {"https://cdn.agentmail.example/a1": PDF, "https://cdn.agentmail.example/a2": PDF}
    gate, store, m, b, *_ = make(tmp_path, [_invoice(1, "a1"), _invoice(2, "a2", filename="invoice-again.pdf")],
                                 plan=_file_each, downloads=same)
    gate.poll()
    assert len(b.uploads) == 1
    first, second = _results(store)
    assert second["copy_of"] == first["file"] and second["again"] is True
    gate.mail.messages["<own-dg@owner.example>"] = from_owner("digest", mid="<own-dg@owner.example>")
    gate.poll()
    text = m.replies[-1]["text"]
    assert text.count("- INV-1.pdf, from jane@acme.example") == 1
    assert "Not filed again: 1 copy of a file the same sender had already sent." in text


def test_identical_bytes_from_another_sender_are_filed_separately(tmp_path):
    same = {"https://cdn.agentmail.example/a1": PDF, "https://cdn.agentmail.example/a2": PDF}
    gate, store, m, b, *_ = make(tmp_path, [_invoice(1, "a1"), _invoice(2, "a2", "Ken <ken@beta.example>", "beta.example")],
                                 plan=_file_each, downloads=same)
    store.set_contacts({"c1": "jane@acme.example", "c2": "ken@beta.example"})
    gate.poll()
    assert len(b.uploads) == 2
    assert not any(r.get("copy_of") for r in _results(store))


def test_a_name_box_changed_is_recorded_as_box_stored_it(tmp_path):
    two = {"https://cdn.agentmail.example/a1": PDF, "https://cdn.agentmail.example/a2": PDF + b" (a different invoice)"}
    gate, store, m, b, *_ = make(tmp_path, [_invoice(1, "a1"), _invoice(2, "a2")], plan=_file_each, downloads=two)
    gate.poll()
    names = [store.file_row(r["file"])["name"] for r in _results(store)]
    assert names == ["INV-1.pdf", "INV-1 (2).pdf"]


def test_an_older_store_gains_the_hash_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE files (num INTEGER PRIMARY KEY AUTOINCREMENT, box_id TEXT UNIQUE NOT NULL, name TEXT NOT NULL, "
                     "folder TEXT NOT NULL, sources TEXT NOT NULL, readers TEXT, msg TEXT, attachment INTEGER, UNIQUE (msg, attachment));"
                     "INSERT INTO files (box_id, name, folder, sources) VALUES ('1', 'a.pdf', 'd1', '[]');")
    db.commit(); db.close()
    s = Store(str(path))
    assert s.file_row("f1")["sha256"] is None
    s.set_file_hash("f1", "ab" * 32)
    assert s.file_row("f1")["sha256"] == "ab" * 32


def test_hash_files_brings_older_records_up_to_date(tmp_path):
    from unshakeable import run
    two = {"https://cdn.agentmail.example/a1": PDF, "https://cdn.agentmail.example/a2": PDF + b" (new)"}
    gate, store, m, b, log, _ = make(tmp_path, [_invoice(1, "a1"), _invoice(2, "a2")], plan=_file_each, downloads=two)
    gate.poll()
    refs = [r["file"] for r in _results(store)]
    store.db.execute("UPDATE files SET sha256 = NULL, name = 'INV-1.pdf'")  # as an older Gate left them
    box_ids = [store.file_row(r)["box_id"] for r in refs]
    b.items = lambda folder: [{"id": box_ids[0], "name": "INV-1.pdf"}, {"id": box_ids[1], "name": "INV-1 (2).pdf"}]
    b.download = lambda file_id, cap: PDF  # in Box, the two turn out to hold the same bytes
    assert run.hash_files(gate) == {"hashed": 2, "renamed": 1, "copies": [{"file": refs[1], "copy_of": refs[0]}]}
    assert store.file_row(refs[1])["name"] == "INV-1 (2).pdf"
    assert run.hash_files(gate) == {"hashed": 0, "renamed": 0, "copies": []}  # safe to rerun


def test_forget_sends_the_ids_to_pinecones_delete(monkeypatch):
    import unshakeable.memory as memory_mod
    seen = []
    monkeypatch.setattr(memory_mod.net, "post_json", lambda url, body, headers=None, **kw: seen.append((url, body)) or {})
    assert Memory("http://gw/p/1").forget(["file:f2", "file:f6"]) == 2
    assert seen == [("http://gw/p/1/indexes/unshakeable-memory/namespaces/mail/documents/delete", {"ids": ["file:f2", "file:f6"]})]


def test_forget_copies_drops_later_copies_and_lists_them_for_box(tmp_path):
    from unshakeable import run
    three = {f"https://cdn.agentmail.example/a{i}": PDF + str(i).encode() for i in (1, 2, 3)}
    mem = FakeMemory()
    gate, store, m, b, log, _ = make(tmp_path, [_invoice(i, f"a{i}") for i in (1, 2, 3)], plan=_file_each,
                                     downloads=three, memory=mem)
    gate.poll()
    refs = [r["file"] for r in _results(store)]
    store.db.execute("UPDATE files SET sha256 = 'same'")  # as hash-files found them: three copies of one file
    out = run.forget_copies(gate)
    assert [c["file"] for c in out["forgotten"]] == refs[1:] and all(c["copy_of"] == refs[0] for c in out["forgotten"])
    assert len(out["delete_in_box"]) == 2
    assert store.file_row(refs[0]) is not None and all(store.file_row(r) is None for r in refs[1:])
    assert mem.forgotten == [f"file:{r}" for r in refs[1:]]
    assert run.forget_copies(gate)["forgotten"] == []  # safe to rerun


# ---- files the owner deleted in Box -------------------------------------------------------

class GoneBox:
    """Box after the owner deleted some files or folders by hand."""
    def __init__(self, box, gone_files=(), gone_folders=()):
        self.box, self.gone_files, self.gone_folders = box, set(gone_files), set(gone_folders)

    def __getattr__(self, name):
        return getattr(self.box, name)

    def items(self, folder):
        from unshakeable import net
        if folder in self.gone_folders:
            raise net.HTTPError(404, b'{"code":"not_found"}', folder)
        return [{"type": "file", "id": u} for u in self.present.get(folder, [])]

    def download(self, file_id, cap):
        from unshakeable import net
        if file_id in self.gone_files:
            raise net.HTTPError(404, b'{"code":"not_found"}', file_id)
        return PDF


def test_sync_box_forgets_what_the_owner_deleted_and_keeps_their_own_files(tmp_path):
    from unshakeable import run
    two = {"https://cdn.agentmail.example/a1": PDF, "https://cdn.agentmail.example/a2": PDF + b"2"}
    mem = FakeMemory()
    gate, store, m, b, log, _ = make(tmp_path, [_invoice(1, "a1"), _invoice(2, "a2")], plan=_file_each, downloads=two, memory=mem)
    gate.poll()
    kept, deleted = [r["file"] for r in _results(store)]
    private = store.folder("777", "Unshakeable/Private", in_inbox=False)
    decoy = store.add_file("888", "passport.txt", private, OWNER_PRIVATE)
    folder_box = store.folder_box_id(store.file_row(kept)["folder"])
    gb = GoneBox(b)
    gb.present = {folder_box: [store.file_row(kept)["box_id"]]}  # the second invoice was deleted; "777" lists nothing
    gate.box = gb
    out = run.sync_box(gate)
    assert out["forgotten"] == [{"file": deleted, "name": "INV-1 (2).pdf"}]
    assert store.file_row(kept) is not None and store.file_row(deleted) is None
    assert store.file_row(decoy) is not None  # the owner's own files are never dropped
    assert mem.forgotten == [f"file:{deleted}"]
    assert run.sync_box(gate)["forgotten"] == []


def test_sync_box_forgets_everything_in_a_deleted_folder(tmp_path):
    from unshakeable import run
    gate, store, m, b, log, _ = make(tmp_path, [_invoice(1, "a1")], plan=_file_each, memory=FakeMemory())
    gate.poll()
    ref = _results(store)[0]["file"]
    gate.box = GoneBox(b, gone_folders={store.folder_box_id(store.file_row(ref)["folder"])})
    gate.box.present = {}
    assert [g["file"] for g in run.sync_box(gate)["forgotten"]] == [ref]


def test_send_me_skips_a_file_deleted_in_box_and_sends_the_next(tmp_path):
    gone, there = {**_invoice_file(1), "box_file_id": "701"}, {**_invoice_file(2), "_id": "file:f2", "title": "INV-0002.pdf",
                                                                "filename": "INV-0002.pdf", "box_file_id": "702",
                                                                "text": "INV-0002.pdf\n\nThe file says:\nSecond invoice."}
    mem = FakeMemory([gone, there])
    gate, store, m, b, *_ = make(tmp_path, [from_owner("send me the invoice")], memory=mem)
    gate.box = GoneBox(b, gone_files={"701"})
    gate.poll()
    r = m.replies[-1]
    assert r["attachments"][0]["filename"] == "INV-0002.pdf" and "Also close" not in r["text"]
    assert mem.forgotten == ["file:f1"]


def test_send_me_says_so_when_everything_that_matched_was_deleted(tmp_path):
    mem = FakeMemory([{**_invoice_file(1), "box_file_id": "701"}])
    gate, store, m, b, *_ = make(tmp_path, [from_owner("send me the invoice")], memory=mem)
    gate.box = GoneBox(b, gone_files={"701"})
    gate.poll()
    r = m.replies[-1]
    assert r["attachments"] is None
    assert r["text"] == 'No file in your Box matches "the invoice" any more: what matched was deleted there.'


# ---- the owner's Library ------------------------------------------------------------------

def _library(b, files, sub=None):
    """Lay out a Library in the fake Box: files at the top, and optionally one subfolder."""
    root = b.ensure_path("451", ["Library"], sealed=True)
    entries = [{"type": "file", **f} for f in files]
    b.listing = {root: entries}
    if sub:
        name, sub_files = sub
        entries.append({"type": "folder", "id": "sub9", "name": name})
        b.listing["sub9"] = [{"type": "file", **f} for f in sub_files]
    return root


def _cv(**kw):
    return {"id": "1", "name": "CV.pdf", "sha1": "a1", "size": 50_000, "modified_at": "2026-12-20T09:00:00Z", **kw}


def _notes(**kw):
    return {"id": "2", "name": "notes.txt", "sha1": "b1", "size": 31, "modified_at": "2026-12-21T09:00:00Z", **kw}


LEASE = {"id": "3", "name": "lease-agreement-2026.pdf", "sha1": "c1", "size": 90_000, "modified_at": "2026-12-22T09:00:00Z"}


def _reading_box(b, texts):
    read = []

    def download(file_id, cap):
        read.append(file_id)
        return texts[file_id]
    b.download = download
    return read


def test_the_library_is_indexed_by_name_folder_and_plain_text(tmp_path):
    from unshakeable import library
    mem = FakeMemory()
    gate, store, m, b, *_ = make(tmp_path, [], memory=mem)
    _library(b, [_cv(), _notes()], sub=("Contracts", [LEASE]))
    read = _reading_box(b, {"2": b"Passport number is in the safe."})
    assert library.sync(gate) == {"files": 3, "new": 3, "updated": 0, "removed": 0}
    docs = {d["_id"]: d for d in mem.docs}
    assert set(docs) == {"lib:1", "lib:2", "lib:3"}
    assert read == ["2"]  # only the plain-text file is read; the Gate never opens a PDF
    assert docs["lib:3"]["folder"] == "Unshakeable/Library/Contracts" and "lease agreement 2026" in docs["lib:3"]["text"]
    assert "The file says:\nPassport number is in the safe." in docs["lib:2"]["text"]
    assert "The file says" not in docs["lib:1"]["text"]
    assert all(d["source"] == "library" and d["kind"] == "file" for d in docs.values())
    assert [r["name"] for r in store.library()] == ["CV.pdf", "notes.txt", "lease-agreement-2026.pdf"]


def test_library_sync_skips_unchanged_reindexes_changed_and_forgets_removed(tmp_path):
    from unshakeable import library
    mem = FakeMemory()
    gate, store, m, b, *_ = make(tmp_path, [], memory=mem)
    _library(b, [_cv(), _notes()])
    _reading_box(b, {"2": b"x"})
    library.sync(gate)
    mem.docs = []
    _library(b, [_cv(sha1="a2")])  # the CV changed; notes.txt was deleted
    assert library.sync(gate) == {"files": 1, "new": 0, "updated": 1, "removed": 1}
    assert [d["_id"] for d in mem.docs] == ["lib:1"] and mem.forgotten == ["lib:2"]
    assert [r["box_id"] for r in store.library()] == ["1"]
    assert library.sync(gate) == {"files": 1, "new": 0, "updated": 0, "removed": 0}


def test_a_big_text_file_is_named_but_not_read(tmp_path):
    from unshakeable import library
    mem = FakeMemory()
    gate, store, m, b, *_ = make(tmp_path, [], memory=mem)
    _library(b, [_notes(size=library.MAX_TEXT_BYTES + 1)])
    read = _reading_box(b, {})
    library.sync(gate)
    assert read == [] and "The file says" not in mem.docs[0]["text"]


def test_a_memory_failure_leaves_the_library_to_be_indexed_next_time(tmp_path):
    from unshakeable import library
    gate, store, m, b, *_ = make(tmp_path, [], memory=FakeMemory(fail=True))
    _library(b, [_cv()])
    with pytest.raises(RuntimeError):
        library.sync(gate)
    assert store.library() == []
    gate.memory = FakeMemory()
    assert library.sync(gate)["new"] == 1


def test_library_files_never_reach_the_policy_or_the_planner(tmp_path):
    from unshakeable import library
    seen = []

    def plan(req):
        seen.append(req)
        return {"actions": []}
    gate, store, m, b, *_ = make(tmp_path, [{**INVOICE, "attachments": []}], memory=FakeMemory(), plan=plan)
    _library(b, [_cv(), _notes()])
    _reading_box(b, {"2": b"x"})
    library.sync(gate)
    gate.poll()
    assert store.context().files == {} and store.files_for("c1") == []
    assert seen and seen[0]["files"] == []
    assert "CV.pdf" not in json.dumps(seen)


def _lib_match(box_id="1", name="CV.pdf"):
    from unshakeable import library
    f = {"id": box_id, "name": name, "path": "Unshakeable/Library", "modified_at": "2026-12-20T09:00:00Z"}
    return {**library.document(f), "_id": library.doc_id(box_id)}


def test_the_owner_gets_a_library_file_by_email(tmp_path):
    mem = FakeMemory([_lib_match()])
    gate, store, m, b, *_ = make(tmp_path, [from_owner("send me my CV")], memory=mem)
    gate.poll()
    r = m.replies[-1]
    assert r["to"] == OWNER and r["attachments"][0]["filename"] == "CV.pdf"
    assert r["text"].startswith("Here is CV.pdf, from Unshakeable/Library.")
    gate.mail.messages["<own-f@owner.example>"] = from_owner("find cv", mid="<own-f@owner.example>")
    gate.poll()
    text = m.replies[-1]["text"]
    assert "1. CV.pdf (in your Library, changed 20 Dec 2026)" in text and "https://app.box.com/file/1" in text
    assert "Changed 20 Dec" not in text  # no snippet of the index's own header


def test_the_library_command_lists_the_owners_files(tmp_path):
    from unshakeable import library
    gate, store, m, b, *_ = make(tmp_path, [from_owner("library")], memory=FakeMemory())
    gate.poll()
    assert m.replies[-1]["text"].startswith("Your Library is empty.")
    _library(b, [_cv()], sub=("Contracts", [LEASE]))
    library.sync(gate)
    gate.mail.messages["<own-l@owner.example>"] = from_owner("library", mid="<own-l@owner.example>")
    gate.poll()
    text = m.replies[-1]["text"]
    assert text.startswith("Your Library has 2 files:")
    assert "- CV.pdf: https://app.box.com/file/1" in text
    assert "- lease-agreement-2026.pdf (in Contracts): https://app.box.com/file/3" in text


def test_send_me_forgets_a_library_file_deleted_in_box(tmp_path):
    from unshakeable import library
    mem = FakeMemory([_lib_match("701", "CV.pdf")])
    gate, store, m, b, *_ = make(tmp_path, [from_owner("send me my CV")], memory=mem)
    store.library_put([{"id": "701", "name": "CV.pdf", "path": "Unshakeable/Library"}])
    gate.box = GoneBox(b, gone_files={"701"})
    gate.poll()
    assert store.library() == [] and mem.forgotten == ["lib:701"]
    assert "deleted there" in m.replies[-1]["text"]


# ---- quoting the line that answers ---------------------------------------------------------

LEASE_DOC = {"_id": "lib:3", "kind": "file", "source": "library", "title": "Lease agreement 2026 (demo).md",
             "text": "Lease agreement 2026 (demo).md\nlease agreement 2026 demo\nIn Unshakeable/Library/Home\nChanged 26 Dec 2026"
                     "\n\nThe file says:\n# Lease agreement 2026 (demo)\n\n- Rent: KES 45,000 a month, due on the 5th\n"
                     "- Notice period: two months' written notice from either side\n- Deposit: KES 90,000"}
CAR_DOC = {"_id": "lib:4", "kind": "file", "source": "library", "title": "Car insurance 2027 (demo).txt",
           "text": "Car insurance 2027 (demo).txt\n\nThe file says:\nCar insurance 2027 (demo)\nInsurer: Demo Insurance Co\n"
                   "Renews on: 15 March 2027\nPremium: KES 38,500 a year"}


def test_a_result_quotes_the_line_that_answers_the_question():
    assert owner._snippet(LEASE_DOC, query="notice period") == "Notice period: two months' written notice from either side"
    assert owner._snippet(LEASE_DOC, query="how much is the rent") == "Rent: KES 45,000 a month, due on the 5th"


def test_words_already_in_the_title_dont_pick_the_line():
    assert owner._snippet(CAR_DOC, query="when does my car insurance renew") == "Renews on: 15 March 2027"


def test_no_matching_line_falls_back_to_the_start():
    assert owner._snippet(CAR_DOC, query="zebra").startswith("Car insurance 2027 (demo) Insurer:")


def test_a_long_line_is_quoted_around_the_match():
    long = {"kind": "email", "title": "Hello", "text": "Hello\n\n" + "word " * 80 + "the deposit is KES 90,000 " + "tail " * 40}
    snip = owner._snippet(long, query="deposit")
    assert snip.startswith("…") and "the deposit is KES 90,000" in snip and len(snip) <= 182


def test_find_quotes_the_answering_line_in_the_reply(tmp_path):
    gate, store, m, *_ = make(tmp_path, [from_owner("find notice period")], memory=FakeMemory([LEASE_DOC]))
    gate.poll()
    assert '"Notice period: two months\' written notice from either side"' in m.replies[-1]["text"]


# ---- only results that share a word with the question ------------------------------------

def test_find_lists_only_results_that_share_a_word_after_the_first(tmp_path):
    noise = [{"_id": "email:e9", "kind": "email", "title": "Coffee next week?", "who": "c1", "sender": "jane@acme.example",
              "received": 1798281600, "category": "meeting", "text": "Coffee next week?\n\nAre you free on Tuesday?"},
             {**_invoice_email(1)}]
    gate, store, m, *_ = make(tmp_path, [from_owner("find notice period")], memory=FakeMemory([LEASE_DOC, *noise]))
    gate.poll()
    text = m.replies[-1]["text"]
    assert text.startswith('Found 1 for "notice period":') and "Coffee" not in text and "INV-0001" not in text


def test_the_first_result_stays_even_when_it_matched_by_meaning_alone(tmp_path):
    gate, store, m, *_ = make(tmp_path, [from_owner("find my resume")], memory=FakeMemory([_lib_match(), LEASE_DOC]))
    gate.poll()
    text = m.replies[-1]["text"]
    assert "1. CV.pdf (in your Library" in text and "Lease" not in text


def test_send_me_lists_as_also_close_only_files_that_share_a_word(tmp_path):
    other_cv = _lib_match("5", "CV 2025 (old).pdf")
    gate, store, m, *_ = make(tmp_path, [from_owner("send me my CV")],
                              memory=FakeMemory([_lib_match(), _invoice_file(1), LEASE_DOC, other_cv]))
    gate.poll()
    also = m.replies[-1]["text"].split("Also close:", 1)[1]
    assert "CV 2025 (old).pdf" in also and "INV-0001" not in also and "Lease" not in also


# ---- PDF and Word files in the Library, read in a Reader fork ---------------------------

def _extracting(gate, texts, fail=()):
    """A fake Reader fork: gets the file as base64 and returns its words."""
    import base64
    seen = []

    def extract(box_id, data_b64):
        seen.append((box_id, base64.b64decode(data_b64)))
        if box_id in fail:
            raise RuntimeError("reader fork: 422 not a PDF or Word file")
        return {"kind": "pdf", "text": texts[box_id], "pages": 1, "truncated": False}
    gate.extract = extract
    return seen


def test_library_pdf_and_word_files_are_read_in_a_reader_fork(tmp_path):
    from unshakeable import library
    mem = FakeMemory()
    gate, store, m, b, *_ = make(tmp_path, [], memory=mem)
    sheet = {"id": "5", "name": "budget.xlsx", "sha1": "e1", "size": 4000, "modified_at": "2026-12-22T09:00:00Z"}
    huge = {"id": "6", "name": "scan.pdf", "sha1": "f1", "size": library.MAX_READ_BYTES + 1, "modified_at": "2026-12-22T09:00:00Z"}
    lease_docx = {**LEASE, "id": "7", "name": "lease.docx"}
    _library(b, [_cv(), lease_docx, sheet, huge])
    downloaded = _reading_box(b, {"1": b"%PDF-1.4 cv", "7": b"PK\x03\x04 lease"})
    seen = _extracting(gate, {"1": "Software engineer, Nairobi.", "7": "Notice period: two months"})
    assert library.sync(gate)["new"] == 4
    assert downloaded == ["1", "7"]  # the sheet isn't read, and the oversized scan isn't downloaded
    assert seen == [("1", b"%PDF-1.4 cv"), ("7", b"PK\x03\x04 lease")]
    docs = {d["_id"]: d for d in mem.docs}
    assert docs["lib:1"]["text"].endswith("The file says:\nSoftware engineer, Nairobi.")
    assert "The file says:\nNotice period: two months" in docs["lib:7"]["text"]
    assert "The file says" not in docs["lib:5"]["text"] and "The file says" not in docs["lib:6"]["text"]


def test_a_library_file_that_cant_be_read_is_still_indexed_by_name(tmp_path):
    from unshakeable import library
    mem = FakeMemory()
    gate, store, m, b, *_ = make(tmp_path, [], memory=mem)
    _library(b, [_cv()])
    _reading_box(b, {"1": b"MZ not a pdf"})
    _extracting(gate, {}, fail={"1"})
    assert library.sync(gate)["new"] == 1
    assert [d["_id"] for d in mem.docs] == ["lib:1"] and "The file says" not in mem.docs[0]["text"]
    events = [json.loads(ln) for ln in (tmp_path / "audit.jsonl").read_text().splitlines()]
    failed = [e for e in events if e["event"] == "library_read_failed"]
    assert len(failed) == 1 and failed[0]["data"]["file"] == "lib:1" and "422" in failed[0]["data"]["error"]


def test_find_quotes_the_answering_line_from_a_library_pdf(tmp_path):
    from unshakeable import library
    mem = FakeMemory()
    gate, store, m, b, *_ = make(tmp_path, [], memory=mem)
    _library(b, [LEASE])
    _reading_box(b, {"3": b"%PDF-1.4 lease"})
    _extracting(gate, {"3": "Lease agreement\nRent: KES 45,000 a month\nNotice period: two months' written notice"})
    library.sync(gate)
    mem.matches = list(mem.docs)
    gate.mail.messages["<own-n@owner.example>"] = from_owner("find notice period", mid="<own-n@owner.example>")
    gate.poll()
    assert "\"Notice period: two months' written notice\"" in m.replies[-1]["text"]



def _audit_events(gate, event):
    return [e for e in (json.loads(line) for line in gate.audit.path.read_text().splitlines()) if e["event"] == event]


def test_find_lists_results_in_the_rerankers_order(tmp_path):
    mem = FakeMemory(MATCHES)
    mem.rerank_order = ["email:m3", "file:f1"]
    gate, store, m, *_ = make(tmp_path, [from_owner("find coffee or the acme invoice")], memory=mem)
    gate.poll()
    text = m.replies[0]["text"]
    assert text.index("Coffee next week?") < text.index("INV-0042.pdf")
    assert _audit_events(gate, "owner_reply")[-1]["data"]["reranked"] is True


def test_send_me_attaches_the_file_the_reranker_puts_first(tmp_path):
    other = {**_invoice_file(9), "_id": "file:f9", "title": "INV-0002.pdf", "filename": "INV-0002.pdf",
             "text": "INV-0002.pdf\nFiled in Unshakeable/Inbox/Invoices\n\nThe second invoice.", "box_file_id": "709"}
    mem = FakeMemory([_invoice_file(1), other])
    mem.rerank_order = ["file:f9", "file:f1"]
    gate, store, m, *_ = make(tmp_path, [from_owner("send me the second invoice")], memory=mem)
    gate.poll()
    assert m.replies[0]["attachments"][0]["filename"] == "INV-0002.pdf"
    assert mem.queries[0]["top_k"] == 20 and mem.queries[0]["kind"] == "file"


def test_a_refused_rerank_still_answers_the_owner_with_todays_search(tmp_path):
    mem = FakeMemory(MATCHES)
    mem.rerank_fails = True
    gate, store, m, *_ = make(tmp_path, [from_owner("find acme invoice")], memory=mem)
    gate.poll()
    assert len(m.replies) == 1 and "INV-0042.pdf" in m.replies[0]["text"]
    assert _audit_events(gate, "owner_reply")[-1]["data"]["reranked"] is False
