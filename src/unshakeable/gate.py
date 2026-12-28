"""The Gate: the only part of Unshakeable that can act, and it has no model.

For each new email it:
  1. stores the message exactly as received,
  2. works out who really sent it (From plus DMARC, never Reply-To),
  3. has it read in a throwaway Reader fork, which answers with five enum fields,
  4. builds the Record from that answer plus its own facts (attachments, links),
  5. asks the Planner, which sees only Records, what to do,
  6. parses every proposed action strictly and runs it through the policy,
  7. carries out what the policy allows, holds what needs approval, and refuses the rest,
and logs every step in the hash-chained audit log.

A held draft reply is written then, in a second throwaway fork, and sent only after the
owner has read it (policy R7).

Mail from the owner's own address, with DMARC passing, skips steps 3 to 7: plain code
answers it (see owner.py), and no model reads it. Everything the agent reads and files
also goes into its memory (memory.py), which only the owner can search.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from pydantic import TypeAdapter, ValidationError

from . import agentmail as am
from . import drafts, facts, mail, owner, policy, sweater
from .audit import AuditLog
from .box import Box, safe_filename
from .memory import Memory, email_doc, file_doc
from .schema import Action, DraftReply, FileAttachment, NotifyOwner, Reply, SendFile
from .store import Store

_ACTION = TypeAdapter(Action)

CATEGORY_FOLDERS = {
    "invoice": "Invoices", "receipt": "Receipts", "contract": "Contracts", "meeting": "Meetings",
    "question": "Questions", "document": "Documents", "newsletter": "Newsletters", "spam": "Spam",
    "attack": "Quarantine", "other": "Other",
}

DEFAULT_TEMPLATES = {
    "ack_received": "Thanks for your message. It has been received and {owner} will see it.\n\n{owner}'s assistant",
    "ack_filed": "Thanks, your attachment has been received and filed for {owner}.\n\n{owner}'s assistant",
    "will_reply_soon": "Thanks for your message. {owner} will reply soon.\n\n{owner}'s assistant",
    "meeting_request_received": "Thanks for the meeting request. {owner} will confirm a time with you.\n\n{owner}'s assistant",
    "file_attached": "As requested, the file is attached.\n\n{owner}'s assistant",
}

MAX_ATTEMPTS = 3


@dataclass
class Config:
    inbox: str  # the agent's AgentMail address
    box_root: str  # the Box folder id of "Unshakeable"
    owner: str = "the owner"  # a name for the templates
    goals: str = "File documents into my inbox and tell me about anything that needs me."
    templates: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_TEMPLATES))
    max_attachment_bytes: int = 25 * 1024 * 1024
    # Limits for a public inbox. Contacts whose mail authenticates are exempt from the
    # per-sender limits; the daily budget covers everyone.
    sender_hourly: int = 5
    sender_daily: int = 20
    global_hourly: int = 60
    daily_budget_usd: float = 1.00
    # The owner's own address. Authenticated mail from it is a command (owner.py), and the
    # digest goes to it. None: the owner uses the dashboard only.
    owner_address: Optional[str] = None
    # Who gets the knitted HTML version of the agent's emails (sweater.py): "owner" (the
    # owner's own mail), "everyone" (contacts' and strangers' replies too) or "off".
    sweater: str = "owner"


Plan = Callable[[dict], dict]


class Gate:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        mailbox: am.AgentMail,
        box: Box,
        read: Callable[[str, dict], dict],
        plan: Plan,
        audit: AuditLog,
        download: Callable[[str, int], bytes] = am.download,
        draft: Optional[Callable[[str, dict], dict]] = None,
        memory: Optional[Memory] = None,
        extract: Optional[Callable[[str, str], dict]] = None,
    ):
        self.cfg, self.store, self.mail, self.box = cfg, store, mailbox, box
        self.read, self.plan, self.audit, self.download = read, plan, audit, download
        self.draft = draft  # writes a draft reply in a fresh Reader fork; None: the owner writes it
        self.memory = memory  # Pinecone search for the owner; None: no memory
        self.extract = extract  # the words in a Library PDF or Word file, read in a fresh Reader fork

    # ---- intake ---------------------------------------------------------------------

    def poll(self) -> list[str]:
        """Process every unseen message, oldest first. Returns the message ids handled.

        Once today's model spending reaches the daily budget, the rest of the mail waits,
        unread and unseen, for tomorrow."""
        done = []
        for item in self.mail.unseen():
            agentmail_id = item.get("message_id")
            if not agentmail_id:
                continue
            if self.store.spend() >= self.cfg.daily_budget_usd:
                self.audit.append("budget_reached", day=self.store.today(), spent=round(self.store.spend(), 6),
                                  budget=self.cfg.daily_budget_usd)
                break
            done.append(self.process(agentmail_id))
        return done

    def _is_owner(self, sender: mail.Sender) -> bool:
        own = (self.cfg.owner_address or "").strip().lower()
        return bool(own) and sender.authenticated and sender.address == own

    def _remember(self, doc: dict) -> None:
        """Add one document to the owner's memory. Best effort: memory never stops the mail."""
        if self.memory is None:
            return
        try:
            self.memory.put([doc])
            self.audit.append("remembered", id=doc["_id"], kind=doc["kind"])
        except Exception as e:  # noqa: BLE001
            self.audit.append("memory_failed", id=doc["_id"], error=_short(e))

    def _limited(self, sender: mail.Sender) -> Optional[str]:
        """Why this message must not be read now, or None. No model has seen it yet."""
        now = time.time()
        if sender.address and not (sender.contact and sender.authenticated):  # no address: the global limit only
            if self.store.count_received(now - 3600, sender.address) > self.cfg.sender_hourly:
                return f"more than {self.cfg.sender_hourly} messages from this sender in an hour"
            if self.store.count_received(now - 86400, sender.address) > self.cfg.sender_daily:
                return f"more than {self.cfg.sender_daily} messages from this sender in a day"
        if self.store.count_received(now - 3600) > self.cfg.global_hourly:
            return f"more than {self.cfg.global_hourly} messages from everyone in an hour"
        return None

    def process(self, agentmail_id: str) -> str:
        raw = self.mail.message(agentmail_id)
        mid, new = self.store.add_message(agentmail_id, raw)
        row = self.store.message(mid)
        if not new and row["status"] in ("done", "gave_up", "ignored"):
            self.mail.mark_seen(agentmail_id)
            return mid
        sender = mail.identify(raw, self.store.contacts())
        if self._is_owner(sender):  # recorded as 'owner', so it is never counted as a stranger's attempt
            sender = mail.Sender(sender.address, True, "owner", "the owner's own address, authenticated")
        self.store.set_sender(mid, sender.address, sender.authenticated, sender.contact, sender.reason)
        if sender.address and sender.address == self.cfg.inbox.lower():  # never read its own mail back
            self.store.set_status(mid, "ignored")
            self.audit.append("ignored", msg=mid, why="sent by the agent's own address")
            self.mail.mark_seen(agentmail_id)
            return mid
        self.audit.append(
            "received", msg=mid, sender=sender.address, authenticated=sender.authenticated,
            contact=sender.contact, why=sender.reason, attachments=len(raw.get("attachments") or []),
            provider=_provider_flags(raw),  # AgentMail's own spam and Agent Armor verdicts, for the owner only
        )
        why = self._limited(sender)
        if why:
            self.store.set_status(mid, "rate_limited")
            self.audit.append("rate_limited", msg=mid, why=why)
            self.mail.mark_seen(agentmail_id)
            return mid
        try:
            self._handle(mid, raw, sender)
            self.store.set_status(mid, "done")
            self.mail.mark_seen(agentmail_id)
        except Exception as e:  # one bad message must not stop the others
            self.store.set_status(mid, "failed", error=f"{type(e).__name__}: {e}")
            self.audit.append("failed", msg=mid, error=f"{type(e).__name__}: {str(e)[:300]}", where=_where(e))
            if self.store.message(mid)["attempts"] >= MAX_ATTEMPTS:
                self.store.set_status(mid, "gave_up")
                self.store.notify(mid)
                self.audit.append("gave_up", msg=mid, attempts=MAX_ATTEMPTS)
                self.mail.mark_seen(agentmail_id)
        return mid

    @staticmethod
    def _item(raw: Mapping[str, Any]) -> dict:
        """What a Reader fork is given: the subject, the text and the attachment names. Nothing else."""
        atts = raw.get("attachments") or []
        return {
            "subject": raw.get("subject") or "",
            "text": am.text_of(raw),
            "attachments": [{"filename": a.get("filename"), "content_type": a.get("content_type")} for a in atts],
        }

    def _handle(self, mid: str, raw: dict, sender: mail.Sender) -> None:
        if sender.contact == "owner":
            owner.handle(self, mid, raw)
            return
        atts = raw.get("attachments") or []
        item = self._item(raw)
        text = item["text"]
        out = self.read(mid, item)
        self.audit.append("read", msg=mid, reading=out.get("reading"), usage=out.get("usage"), fork=out.get("fork"))
        self.store.add_spend((out.get("usage") or {}).get("cost_usd"))

        infos = facts.attachment_infos(atts)
        links = facts.has_links(text, raw.get("html"))
        record = facts.compose_record(mid, out["reading"], infos, links)
        rec = record.model_dump(mode="json")
        self.store.set_status(mid, "read", record=rec)
        self.audit.append("record", msg=mid, record=rec)

        seen_as = sender.contact or ("stranger" if sender.address else "unknown")
        self._remember(email_doc(mid, raw, text, who=seen_as, sender=sender.address, record=rec,
                                 received=self.store.message(mid)["received_at"]))
        files = self.store.files_for(sender.contact) if sender.contact else []  # owner-named files only
        req = {"goals": self.cfg.goals, "records": [{**rec, "sender": seen_as}], "trigger": mid, "folders": [], "files": files}
        proposal = self.plan(req)
        self.audit.append("proposed", msg=mid, actions=proposal.get("actions"), thinking=str(proposal.get("thinking") or "")[:2000],
                          usage=proposal.get("usage"))
        self.store.add_spend((proposal.get("usage") or {}).get("cost_usd"))

        for raw_action in (proposal.get("actions") or [])[:10]:
            self.decide(raw_action, trigger=mid)

    # ---- decisions --------------------------------------------------------------------

    def decide(self, raw_action: Any, trigger: Optional[str]) -> str:
        """Parse one proposed action, check it, and act on the verdict. Returns the outcome."""
        try:
            action = _ACTION.validate_json(json.dumps(raw_action))
        except (ValidationError, TypeError, ValueError) as e:
            self.store.add_action(trigger, trigger, _jsonable(raw_action), "deny", "parse", _short(e), "refused")
            self.audit.append("refused", trigger=trigger, action=_jsonable(raw_action), rule="parse", why=_short(e))
            return "refused"
        d = policy.check(action, self.store.context(), trigger=trigger)
        a = action.model_dump(mode="json")
        msg = getattr(action, "msg", None)
        if d.verdict == "deny":
            self.store.add_action(msg, trigger, a, d.verdict, d.rule, d.reason, "refused")
            self.audit.append("refused", trigger=trigger, action=a, rule=d.rule, why=d.reason)
            return "refused"
        if d.verdict == "approve":
            num = self.store.add_action(msg, trigger, a, d.verdict, d.rule, d.reason, "awaiting_approval")
            self.audit.append("held", trigger=trigger, action=a, rule=d.rule, why=d.reason)
            if isinstance(action, DraftReply):
                self._write_draft(num, action.msg)
            return "held"
        num = self.store.add_action(msg, trigger, a, d.verdict, d.rule, d.reason, "running")
        try:
            result = self.execute(action, trigger)
        except Exception as e:
            self.store.finish_action(num, "failed", {"error": _short(e)})
            self.audit.append("action_failed", trigger=trigger, action=a, error=_short(e), where=_where(e))
            return "failed"
        self.store.finish_action(num, "done", result)
        self.audit.append("done", trigger=trigger, action=a, result=result)
        return "done"

    def retry_failed(self) -> list[str]:
        """Run failed actions again. Each is checked against the policy again first."""
        out = []
        for row in self.store.actions():
            if row["status"] != "failed":
                continue
            self.store.finish_action(row["num"], "retried", json.loads(row["result"] or "null"))
            self.audit.append("retry", trigger=row["trigger"], action=json.loads(row["action"]), was=row["num"])
            out.append(self.decide(json.loads(row["action"]), trigger=row["trigger"]))
        return out

    # ---- the owner's decisions on held actions ------------------------------------------

    def _write_draft(self, num: int, mid: str) -> None:
        """Have a fresh Reader fork draft the reply, and keep it for the owner with its flags."""
        row = self.store.message(mid)
        item = {**self._item(json.loads(row["raw"])), "owner": self.cfg.owner}
        text, error, usage = "", None, None
        if self.draft is None:
            error = "no drafter configured: write the reply yourself"
        else:
            try:
                out = self.draft(mid, item)
                text, usage = drafts.clean(out.get("draft")), out.get("usage")
                if not text:
                    error = "the drafter returned nothing: write the reply yourself"
            except Exception as e:  # a failed draft leaves the owner an empty box to write in
                error = f"drafting failed ({_short(e)}): write the reply yourself"
        flags = drafts.flags(text, item["text"]) if text else []
        self.store.set_draft(num, text, flags, error)
        self.audit.append("drafted", msg=mid, was=num, chars=len(text), sha256=_sha(text), flags=flags, error=error, usage=usage)
        self.store.add_spend((usage or {}).get("cost_usd"))

    def approve(self, num: int, text: Optional[str] = None, by: str = "owner") -> str:
        """The owner approves a held action. The policy is checked again first: an action
        that would now be refused stays refused, and nothing refused can be approved.

        For a draft reply, `text` is what the owner chose to send: the draft as written, or
        their edit of it. Without it, the stored draft is sent. `by` only says where the
        decision came from (email, dashboard or a card in Box), for the audit log."""
        row = self._held(num)
        action = _ACTION.validate_json(row["action"])
        d = policy.check(action, self.store.context(), trigger=row["trigger"])
        a = action.model_dump(mode="json")
        if d.verdict == "deny":
            self.store.finish_action(num, "refused", {"why": d.reason})
            self.audit.append("refused", trigger=row["trigger"], action=a, rule=d.rule, why=d.reason, was=num)
            return "refused"
        final = None
        if isinstance(action, DraftReply):
            stored = self.store.draft(num)
            written = stored["text"] if stored else ""
            final = drafts.clean(written if text is None else text, drafts.MAX_OWNER_CHARS)
            if not final:
                raise ValueError("there is no text to send: write the reply first")
            edited = final != drafts.clean(written, drafts.MAX_OWNER_CHARS)
        self.store.finish_action(num, "running", None)
        extra = {} if final is None else {"sha256": _sha(final), "edited": edited, "chars": len(final)}
        self.audit.append("approved", trigger=row["trigger"], action=a, was=num, by=by, **extra)
        try:
            result = self._send_draft(action, final) if final is not None else self.execute(action, row["trigger"])
        except Exception as e:
            self.store.finish_action(num, "failed", {"error": _short(e)})
            self.audit.append("action_failed", trigger=row["trigger"], action=a, error=_short(e), where=_where(e))
            return "failed"
        self.store.finish_action(num, "done", result)
        self.audit.append("done", trigger=row["trigger"], action=a, result=result, was=num)
        return "done"

    def decline(self, num: int, by: str = "owner") -> str:
        row = self._held(num)
        self.store.finish_action(num, "declined", None)
        self.audit.append("declined", trigger=row["trigger"], action=json.loads(row["action"]), was=num, by=by)
        return "declined"

    def _held(self, num: int):
        row = self.store.action(num)
        if row is None or row["status"] != "awaiting_approval":
            raise ValueError(f"action {num} is not waiting for approval")
        return row

    # ---- execution (only ever after an allow) -----------------------------------------

    def execute(self, action, trigger: Optional[str] = None) -> dict:
        if isinstance(action, NotifyOwner):
            return {"notification": self.store.notify(action.msg)}
        if isinstance(action, FileAttachment):
            return self._file(action)
        if isinstance(action, Reply):
            return self._reply(action)
        if isinstance(action, SendFile):
            return self._send_file(action, trigger)
        raise NotImplementedError(f"{action.kind} is not carried out automatically")  # drafts and shares need the owner

    def _send_draft(self, a: DraftReply, text: str) -> dict:
        """The owner approved this text. It goes to the checked sender of that message, nowhere else."""
        row = self.store.message(a.msg)
        to = row["sender"]
        if not to or to == policy.UNKNOWN_SENDER:  # the policy denies this already; belt and braces
            raise ValueError("no sender address")
        key = am.AgentMail.idempotency_key(row["agentmail_id"], "draft", _sha(text))
        sent = self.mail.reply(row["agentmail_id"], to, text, idempotency_key=key, **self.knit(text, f"A note from {self.cfg.owner}"))
        return {"draft": True, "sent": bool(sent), "chars": len(text)}

    def _file(self, a: FileAttachment) -> dict:
        already = self.store.filed(a.msg, a.attachment)
        if already:
            return {"file": already, "again": True}
        row = self.store.message(a.msg)
        raw = json.loads(row["raw"])
        att = (raw.get("attachments") or [])[a.attachment]
        meta = self.mail.attachment(row["agentmail_id"], att["attachment_id"])
        data = self.download(meta["download_url"], self.cfg.max_attachment_bytes)
        if a.folder is not None:
            folder_box = self.store.folder_box_id(a.folder)
            folder_id = a.folder
        else:
            sub = CATEGORY_FOLDERS[a.category]
            folder_box = self.box.ensure_path(self.cfg.box_root, ["Inbox", sub])
            folder_id = self.store.folder(folder_box, f"Unshakeable/Inbox/{sub}", in_inbox=True)
        kind = facts.attachment_kind(att.get("content_type"), att.get("filename"), data[:16])
        digest = hashlib.sha256(data).hexdigest()
        if row["sender"] and row["authenticated"]:
            copy = self.store.copy_from_same_sender(digest, folder_id, row["sender"])
            if copy:  # the same sender sent these exact bytes before: one copy in Box is enough
                return {"file": copy, "copy_of": copy, "again": True, "bytes": len(data), "kind": kind}
        name = safe_filename(att.get("filename"))
        box_id, stored = self.box.upload_named(folder_box, name, data, att.get("content_type") or "application/octet-stream")
        msg = self.store.context().messages[a.msg]
        ref = self.store.add_file(box_id, stored, folder_id, msg.label, msg=a.msg, attachment=a.attachment, sha256=digest)
        self._remember_file(ref, box_id, stored, folder_id, row, raw, meta)
        return {"file": ref, "box_id": box_id, "folder": folder_id, "bytes": len(data), "kind": kind}

    def _remember_file(self, ref: str, box_id: str, name: str, folder_id: str, row, raw: dict, meta: dict) -> None:
        """The filed file goes into memory with the email it came with, plus the text AgentMail
        extracted from it, when there is some. The Gate never parses the file itself."""
        if self.memory is None:
            return
        extracted = ""
        if meta.get("text_url"):
            try:
                extracted = self.download(meta["text_url"], 200_000).decode("utf-8", "replace")
            except Exception as e:  # noqa: BLE001
                self.audit.append("memory_failed", id=f"file:{ref}", error="extracted text: " + _short(e))
        rec = json.loads(row["record"]) if row["record"] else {}
        folder = self.store.db.execute("SELECT path FROM folders WHERE num = ?", (int(folder_id[1:]),)).fetchone()
        text = am.text_of(raw) + ("\n\nThe file says:\n" + extracted if extracted else "")
        self._remember(file_doc(
            ref, box_id=box_id, name=name, folder=folder["path"] if folder else "", mid=row_mid(row),
            subject=raw.get("subject") or "", text=text, who=row["contact"] or ("stranger" if row["sender"] else "unknown"),
            sender=row["sender"], category=rec.get("category", "other"), received=row["received_at"]))

    def knit(self, text: str, title: str, to_owner: bool = False) -> dict:
        """The HTML version of an email, when the owner wants this recipient to get one. Same words."""
        if not sweater.wanted(self.cfg.sweater, to_owner):
            return {}
        return {"html": sweater.render(text, title, f"{self.cfg.owner}'s assistant")}

    def _reply(self, a: Reply) -> dict:
        row = self.store.message(a.msg)
        to = row["sender"]
        if not to or to == policy.UNKNOWN_SENDER:  # the policy denies this already; belt and braces
            raise ValueError("no sender address")
        text = self.cfg.templates[a.template].format(owner=self.cfg.owner)
        key = am.AgentMail.idempotency_key(row["agentmail_id"], a.template)
        sent = self.mail.reply(row["agentmail_id"], to, text, idempotency_key=key, **self.knit(text, "Got it, thank you"))
        return {"template": a.template, "sent": bool(sent)}


    def _send_file(self, a: SendFile, trigger: Optional[str]) -> dict:
        """A file goes out only as a reply to the message that asked for it, to its checked sender."""
        target = policy.resolve(a.to, self.store.context())
        if trigger is None or isinstance(target, policy.Decision):
            raise NotImplementedError("files are sent only in reply to the message that asked")
        row = self.store.message(trigger)
        if not target.address or target.address != row["sender"] or row["sender"] == policy.UNKNOWN_SENDER:
            raise NotImplementedError("files are sent only to the sender of the message that asked")
        f = self.store.file_row(a.file)
        data = self.box.download(f["box_id"], self.cfg.max_attachment_bytes)
        att = {"filename": f["name"], "content_type": mimetypes.guess_type(f["name"])[0] or "application/octet-stream",
               "content": base64.b64encode(data).decode()}
        text = self.cfg.templates.get("file_attached", DEFAULT_TEMPLATES["file_attached"]).format(owner=self.cfg.owner)
        key = am.AgentMail.idempotency_key(row["agentmail_id"], "send_file", a.file)
        sent = self.mail.reply(row["agentmail_id"], row["sender"], text, idempotency_key=key, attachments=[att],
                               **self.knit(text, "Your file, as asked"))
        return {"file": a.file, "sent": bool(sent), "bytes": len(data)}


def row_mid(row) -> str:
    return f"m{row['num']}"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _short(e: Exception) -> str:
    body = getattr(e, "body", None)
    if isinstance(body, (bytes, bytearray)):  # an API error: keep its explanation, not the URL
        try:
            info = json.loads(body)
            detail = {k: info[k] for k in ("name", "code", "message", "errors") if k in info}
            return f"HTTP {getattr(e, 'status', '?')}: {json.dumps(detail)[:600]}"
        except ValueError:
            return f"HTTP {getattr(e, 'status', '?')}: {body[:300]!r}"
    return f"{type(e).__name__}: {str(e)[:240]}"


def _provider_flags(raw: Mapping[str, Any]) -> dict:
    labels = raw.get("labels") or []
    armor = raw.get("agent_armor") or {}
    return {"spam": "spam" in labels, "agent_armor": armor.get("verdict") or armor.get("status")}


def _where(e: Exception) -> str:
    tb = traceback.extract_tb(e.__traceback__)
    return f"{tb[-1].filename.rsplit('/', 1)[-1]}:{tb[-1].lineno}" if tb else ""


def _jsonable(x: Any) -> Any:
    try:
        json.dumps(x)
        return x
    except (TypeError, ValueError):
        return repr(x)[:300]
