"""The owner's own channel: email the agent from your own address and it answers you.

Only a message whose From is the owner's address, with DMARC passing for that domain,
gets here. Anyone can type the owner's address into From; only the owner's mail
provider can make DMARC pass for it.

Plain code reads the command; no model sees the owner's mail. The command is the first
line the owner wrote (quoted text and forwarded mail below it are ignored), or the
subject when the body is empty:

  find <words>      search every email and filed file (also: search, or just ask)
  send me <words>   the best-matching filed file, attached
  waiting           what is held for the owner's OK, drafts in full
  approve <n>       approve held action n (the policy is checked again first)
  decline <n>       decline held action n
  digest            what happened in the last 24 hours
  help              this list

Every answer goes to the owner's address only, as a reply to the owner's message.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import time
from collections import Counter
from typing import TYPE_CHECKING, Any, Mapping, Optional

from . import agentmail as am
from . import net, outbox

if TYPE_CHECKING:  # pragma: no cover
    from .gate import Gate

HELP = """Here is what I can do when you email me from this address. Put one command on the first line, or in the subject.

- find <words>: I search every email and file I've handled, and your Library. You can also just ask, like "where is the Acme invoice?"
- send me <words>: I attach the best-matching file from your Box, like "send me my CV".
- library: what's in your Library. Put any file in the Unshakeable/Library folder in your Box and I can find it and send it to you.
- To send a file to a contact, put it in their folder in Unshakeable/Outbox in your Box (each folder is named with a contact's address). I send it within a few minutes and tell you.
- waiting: what's waiting for your OK, with drafts in full.
- approve <n>, or decline <n>: your decision on waiting item n.
- digest: the last 24 hours."""

TITLES = {"help": "What I can do", "find": "What I found", "send": "Your file", "library": "Your Library",
          "waiting": "Waiting for you", "approve": "Done", "decline": "Declined", "digest": "Your digest"}

QUOTE_START = re.compile(r"^(>|On .{4,200} wrote:\s*$|-{2,} ?(Original|Forwarded) [Mm]essage ?-{2,}|From: )")
PREFIX = re.compile(r"^\s*((re|fwd?|aw|sv)\s*:\s*)+", re.I)
MAX_FILE = 20 * 1024 * 1024


def command_line(raw: Mapping[str, Any]) -> str:
    """The first line the owner wrote above any quoted or forwarded text, else the subject."""
    for line in am.text_of(raw).splitlines():
        line = line.strip()
        if QUOTE_START.match(line):
            break
        if line:
            return line[:500]
    return PREFIX.sub("", raw.get("subject") or "").strip()[:500]


def parse(line: str) -> tuple[str, str]:
    """(verb, argument). Anything that isn't a known command is a search."""
    s = line.strip()
    low = s.lower()
    if not s or low in ("help", "?", "commands"):
        return "help", ""
    if low in ("waiting", "held", "pending", "approvals"):
        return "waiting", ""
    if low in ("digest", "today", "summary", "status"):
        return "digest", ""
    if low in ("library", "my library", "my files"):
        return "library", ""
    m = re.fullmatch(r"(approve|decline)\s+#?(\d{1,9})\.?", low)
    if m:
        return m.group(1), m.group(2)
    m = re.match(r"(send me|send|get|attach)\s+(.+)", s, re.I)
    if m:
        return "send", m.group(2).strip()
    m = re.match(r"(find|search|look for|look up)\s+(.+)", s, re.I)
    if m:
        return "find", m.group(2).strip()
    return "find", s


# ---- formatting ------------------------------------------------------------------------

def _day(ts: Any) -> str:
    try:
        return time.strftime("%d %b %Y", time.gmtime(int(ts)))
    except (TypeError, ValueError):
        return "?"


def _who(match: Mapping[str, Any]) -> str:
    if match.get("source") == "library":
        return "your Library"
    who, sender = match.get("who") or "", match.get("sender") or ""
    if who in ("stranger", "unknown"):
        return f"a stranger ({sender})" if sender else "a stranger"
    return sender or who or "?"


FILE_SAYS = "\n\nThe file says:\n"
FOOTER = re.compile(r"\s*(--\s*)?Sent via AgentMail\b.*$", re.S | re.I)
SHOWN = 5


STOP = {"a", "an", "and", "are", "at", "be", "can", "do", "does", "for", "from", "how", "i", "in", "is", "it", "me",
        "my", "of", "on", "or", "the", "to", "was", "what", "when", "where", "which", "who", "why", "with", "you", "your"}


def _terms(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP]


def _same(t: str, w: str) -> bool:
    """One word of the question against one word of the text: equal, or sharing their first
    five letters when both are long enough (renew, renews; notice, notices)."""
    return t == w or (len(t) >= 4 and len(w) >= 4 and t[:5] == w[:5])


def relevant(match: Mapping[str, Any], query: str) -> bool:
    """Whether a result shares at least one word with the owner's question. The search also
    matches by meaning, which finds the right thing first but then fills the list with
    whatever else there is; only the first result is shown without a shared word."""
    asked = _terms(query)
    if not asked:
        return True
    words = set(_terms(f"{match.get('title') or ''} {match.get('text') or ''}"))
    return any(_same(t, w) for t in asked for w in words)


def _best_line(body: str, query: str, title: str, n: int) -> Optional[str]:
    """The line that answers the question best. Words already in the title don't count:
    the title is why the result was found, so the line that matters says something more."""
    asked = [t for t in _terms(query) if not any(_same(t, w) for w in _terms(title))]
    best, score = None, 0
    for line in body.splitlines():
        words = _terms(line)
        hits = sum(1 for t in asked if any(_same(t, w) for w in words))
        if hits > score:
            best, score = line, hits
    if best is None:
        return None
    best = re.sub(r"\s+", " ", best).strip().lstrip("-*# ").strip()
    first = min((m.start() for t in asked for m in re.finditer(r"[a-z0-9]+", best.lower()) if _same(t, m.group())), default=0)
    start = 0 if first < n // 2 else best.rfind(" ", 0, first - 40) + 1
    piece = best[start:start + n]
    return ("…" if start else "") + piece + ("…" if start + n < len(best) else "")


def _snippet(match: Mapping[str, Any], n: int = 180, query: str = "") -> str:
    """What a result says. For a file, the text inside it when there is some; otherwise
    the email's body. Given the owner's question, the line that answers it; otherwise the
    start. Mail-service footers are left out."""
    text = match.get("text") or ""
    if match.get("kind") == "file" and FILE_SAYS in text:
        body = text.split(FILE_SAYS, 1)[1]
    elif match.get("source") == "library":
        return ""  # a library file the agent didn't read: its name and folder say it all
    else:
        body = text.split("\n\n", 1)[-1]
    body = FOOTER.sub("", body)
    if query:
        line = _best_line(body, query, str(match.get("title") or ""), n)
        if line:
            return line
    body = re.sub(r"\s+", " ", body).strip()
    return body[:n] + ("…" if len(body) > n else "")


def dedupe(matches: list[dict]) -> list[tuple[dict, int]]:
    """One entry per distinct email or file, with how many copies were found. The same
    email sent twice, or the same file filed twice, is shown once."""
    out: list[tuple[dict, int]] = []
    where: dict[tuple, int] = {}
    for m in matches:
        key = (m.get("kind"), (m.get("title") or "").strip().lower(),
               (m.get("sender") or "").strip().lower(), _snippet(m, 400))
        if key in where:
            i = where[key]
            out[i] = (out[i][0], out[i][1] + 1)
        else:
            where[key] = len(out)
            out.append((m, 1))
    return out


def format_results(query: str, matches: list[dict]) -> str:
    groups = [g for i, g in enumerate(dedupe(matches)) if i == 0 or relevant(g[0], query)][:SHOWN]
    if not groups:
        return f'Nothing found for "{query}". Try other words, or "help".'
    lines = [f'Found {len(groups)} for "{query}":', ""]
    for i, (m, n) in enumerate(groups, 1):
        copies = f", {n} copies" if n > 1 else ""
        if m.get("source") == "library":
            lines.append(f"{i}. {m.get('title')} (in your Library, changed {_day(m.get('received'))}{copies})")
            lines.append(f"In {m.get('folder')}: https://app.box.com/file/{m.get('box_file_id')}")
        elif m.get("kind") == "file":
            lines.append(f"{i}. {m.get('title')} (a file from {_who(m)}, {_day(m.get('received'))}{copies})")
            lines.append(f"In {m.get('folder')}: https://app.box.com/file/{m.get('box_file_id')}")
        else:
            lines.append(f"{i}. {m.get('title')} (an email from {_who(m)}, {_day(m.get('received'))}, "
                         f"{m.get('category')}{copies})")
        snip = _snippet(m, query=query)
        if snip:
            lines.append(f"\"{snip}\"")
        lines.append("")
    lines.append('Reply "send me <words>" and I\'ll attach a file.')
    return "\n".join(lines)


def _oneline(s: Any, n: int = 120) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(s or "")).strip()
    return s[:n] + ("…" if len(s) > n else "")


def about_email(gate: "Gate", mid: Optional[str]) -> str:
    """The email an action is about, the way the owner would name it: its subject and sender."""
    row = gate.store.message(mid) if mid else None
    if row is None:
        return f"email {mid}" if mid else "an email"
    subject = _oneline(json.loads(row["raw"] or "{}").get("subject"))
    sender = row["sender"] or "an unknown sender"
    return f"the email \"{subject}\" from {sender}" if subject else f"the email from {sender} (no subject)"


def _file_name(gate: "Gate", ref: Any) -> str:
    f = gate.store.file_row(str(ref)) if ref else None
    return f["name"] if f is not None else str(ref)


def _recipient(gate: "Gate", to: Any) -> str:
    to = str(to)
    if to.startswith("sender:"):
        row = gate.store.message(to.split(":", 1)[1])
        return (row["sender"] if row is not None else None) or "the sender"
    return gate.store.contacts().get(to) or to


def library_list(gate: "Gate", limit: int = 30) -> str:
    rows = gate.store.library()
    if not rows:
        return ("Your Library is empty. Put files in the Unshakeable/Library folder in your Box, and within "
                "15 minutes I can find them and send them to you.")
    lines = [f"Your Library has {len(rows)} {'file' if len(rows) == 1 else 'files'}:", ""]
    for r in rows[:limit]:
        where = r["path"].removeprefix("Unshakeable/Library").strip("/")
        lines.append(f"- {r['name']}" + (f" (in {where})" if where else "") + f": https://app.box.com/file/{r['box_id']}")
    if len(rows) > limit:
        lines.append(f"…and {len(rows) - limit} more.")
    lines += ["", 'Reply "send me <words>" for any of them.']
    return "\n".join(lines)


def describe_action(gate: "Gate", a: Mapping[str, Any], done: bool = False) -> str:
    """One held action in plain words: what it will do, or (done=True) what it did."""
    kind, about = a.get("kind"), about_email(gate, a.get("msg"))
    if kind == "reply":
        return (f"{'replied' if done else 'reply'} to {about} with your template \"{a.get('template')}\"")
    if kind == "draft_reply":
        return f"{'sent' if done else 'send'} the drafted reply to {about}"
    if kind == "file_attachment":
        return f"{'saved' if done else 'save'} the attachment of {about} into your Box"
    if kind == "send_file":
        return f"{'sent' if done else 'send'} {_file_name(gate, a.get('file'))} to {_recipient(gate, a.get('to'))}"
    return str(kind)


OUTCOME = {
    "declined": "#{n}: declined. Nothing was sent.",
    "refused": "#{n}: not done. The policy refused it when I checked again, so it can't be approved.",
    "failed": "#{n}: approved, but it failed when I tried it. Reply \"waiting\" to see what's left; the error is in your log.",
}


def answer(gate: "Gate", num: int, verb: str, text: Optional[str] = None, by: str = "owner") -> tuple[str, str]:
    """Approve or decline held action `num` (the Gate checks the policy again first), and
    say what happened in the owner's words. Used for email commands and for cards in Box."""
    row = gate.store.action(num)
    if row is None or row["status"] != "awaiting_approval":
        return "not_waiting", f"#{num} isn't waiting for you. Reply \"waiting\" to see what is."
    action = json.loads(row["action"])
    try:
        out = gate.approve(num, text, by=by) if verb == "approve" else gate.decline(num, by=by)
    except ValueError as e:
        out = f"not done: {e}"
    if out == "done":
        return out, f"#{num}: done. I {describe_action(gate, action, done=True)}."
    return out, (OUTCOME[out].format(n=num) if out in OUTCOME else f"#{num}: {out}.")


def waiting_item(gate: "Gate", r) -> list[str]:
    """One waiting action as the owner reads it: what it does, why it waits, any draft."""
    a = json.loads(r["action"])
    what = describe_action(gate, a)
    lines = [f"#{r['num']}: {what[0].upper()}{what[1:]}.", f"   Why it waits: {r['reason']}"]
    d = gate.store.draft(r["num"]) if a.get("kind") == "draft_reply" else None
    if d is not None:
        lines.append("   The draft:")
        lines += ["   | " + x for x in (d["text"] or "(empty)").splitlines()]
        flags = json.loads(d["flags"] or "[]")
        if flags:
            lines.append("   Flags: " + "; ".join(str(f) for f in flags))
    return lines


def waiting(gate: "Gate") -> str:
    rows = [r for r in gate.store.actions() if r["status"] == "awaiting_approval"]
    if not rows:
        return "Nothing is waiting for you."
    lines = [f"{len(rows)} waiting for your OK:", ""]
    for r in rows:
        lines += waiting_item(gate, r) + [""]
    lines.append('Reply "approve <n>" or "decline <n>".')
    if any(gate.store.card(r["num"]) is not None for r in rows):
        lines.append("Or, in your Box, move an item's card from Unshakeable/Waiting into Approved or Declined.")
    return "\n".join(lines)


def provenance(gate: "Gate", f: Mapping[str, Any]) -> str:
    """Where a filed file came from: who sent it, whether their address was proven, and what
    the Reader made of the email. Box's connector refuses comments and descriptions, so this
    lives in the digest, which is written into Box every day."""
    link = f"https://app.box.com/file/{f['box_id']}"
    m = gate.store.message(f["msg"]) if f["msg"] else None
    if m is None:
        return f"{f['name']}: {link}"
    who = "your contact" if m["contact"] else "a stranger"
    proof = "address proven by DMARC" if m["authenticated"] else "address not proven"
    category = json.loads(m["record"]).get("category") if m["record"] else None
    read = f", read as {category}" if category else ""
    return f"{f['name']}, from {m['sender'] or 'an unknown sender'} ({who}, {proof}){read}: {link}"


def digest(gate: "Gate", since: Optional[float] = None, now: Optional[float] = None) -> str:
    """The last 24 hours, from the Gate's own records. Plain code; no model."""
    now = now or time.time()
    since = since if since is not None else now - 86400
    db = gate.store.db
    msgs = list(db.execute("SELECT * FROM messages WHERE received_at >= ? ORDER BY num", (since,)))
    msgs = [m for m in msgs if m["status"] != "ignored" and m["contact"] != "owner"]
    contacts = sum(1 for m in msgs if m["contact"])
    limited = sum(1 for m in msgs if m["status"] == "rate_limited")
    cats = Counter(json.loads(m["record"]).get("category") for m in msgs if m["record"])
    acts = list(db.execute("SELECT * FROM actions WHERE created_at >= ? ORDER BY num", (since,)))
    done = [r for r in acts if r["status"] == "done"]
    refused = Counter(r["rule"] for r in acts if r["status"] == "refused")
    held = [r for r in gate.store.actions() if r["status"] == "awaiting_approval"]
    when = time.strftime("%a %d %b %Y", time.gmtime(now))
    lines = [f"Your digest for {when} (UTC), the last 24 hours.", ""]
    lines.append(f"Emails: {len(msgs)}. From contacts: {contacts}. From strangers: {len(msgs) - contacts}"
                 + (f", of which {limited} went over the limit and weren't read." if limited else "."))
    if cats:
        lines.append("By kind: " + ", ".join(f"{k} {v}" for k, v in cats.most_common()) + ".")
    filing = [(r, json.loads(r["result"] or "{}")) for r in done if json.loads(r["action"]).get("kind") == "file_attachment"]
    new_files = [gate.store.file_row(res["file"]) for _, res in filing if res.get("file") and not res.get("again")]
    new_files = [f for f in new_files if f is not None]
    copies = sum(1 for _, res in filing if res.get("copy_of"))
    if new_files:
        lines += ["", "Filed into your Box:"]
        lines += [f"- {provenance(gate, f)}" for f in new_files]
    if copies:
        lines.append(f"Not filed again: {copies} {'copy' if copies == 1 else 'copies'} of a file the same sender had already sent.")
    lines += outbox.digest_lines(gate, since)
    from . import cards  # here, not at the top: cards uses this module
    lines += cards.digest_lines(gate, since)
    replies = sum(1 for r in done if json.loads(r["action"]).get("kind") in ("reply", "send_file", "draft_reply"))
    if replies:
        lines.append(f"\nReplies sent for you: {replies}.")
    if held:
        lines += ["", f"Waiting for your OK: {len(held)}. Reply \"waiting\" to see them."]
    if refused:
        lines += ["", "Blocked: " + ", ".join(f"{n} by {rule}" for rule, n in sorted(refused.items()))
                  + ". Nothing was sent, shared or deleted because an email asked."]
    lib = gate.store.library()
    if lib:
        fresh = sum(1 for r in lib if r["indexed_at"] >= since)
        lines += ["", f"Your Library: {len(lib)} {'file' if len(lib) == 1 else 'files'}"
                  + (f", {fresh} new or changed." if fresh else ".")]
    lines += ["", f"Model spending today: ${gate.store.spend():.4f}."]
    return "\n".join(lines)


# ---- the handler ---------------------------------------------------------------------------

def handle(gate: "Gate", mid: str, raw: Mapping[str, Any]) -> dict:
    """Answer one message from the owner. Returns what was done, for the log."""
    row = gate.store.message(mid)
    verb, arg = parse(command_line(raw))
    gate.audit.append("owner_command", msg=mid, command=verb, argument=arg[:200])
    attachments = None
    result: dict[str, Any] = {"command": verb}
    if verb == "help":
        text = HELP
    elif verb == "waiting":
        text = waiting(gate)
    elif verb == "digest":
        text = digest(gate)
    elif verb == "library":
        text = library_list(gate)
    elif verb in ("approve", "decline"):
        out, text = answer(gate, int(arg), verb)
        if out != "not_waiting":
            result["outcome"] = out
    elif gate.memory is None:
        text = "Search isn't set up on this agent yet."
    elif verb == "send":
        matches, result["reranked"] = gate.memory.find(arg, top_k=8, kind="file")
        result["matches"] = len(matches)
        if not matches:
            text = f'No filed file matches "{arg}".'
        else:
            groups, deleted, best, data = dedupe(matches), [], None, b""
            for m, _ in groups:
                try:
                    data = gate.box.download(m["box_file_id"], MAX_FILE)
                except net.HTTPError as e:
                    if e.status != 404:
                        raise
                    deleted.append(m)  # deleted in Box since it was filed: forget it, try the next
                    continue
                best = m
                break
            if deleted:
                refs = [str(m.get("_id", "")).split(":", 1)[-1] for m in deleted]
                for m, ref in zip(deleted, refs):
                    if m.get("source") == "library":
                        gate.store.library_drop([ref])
                    elif re.fullmatch(r"f\d+", ref):
                        gate.store.drop_file(ref)
                gate.memory.forget(m.get("_id") for m in deleted)
                gate.audit.append("deleted_in_box", files=refs)
                result["deleted_in_box"] = len(deleted)
                groups = [(m, n) for m, n in groups if m not in deleted]
        if matches and best is None:
            text = f'No file in your Box matches "{arg}" any more: what matched was deleted there.'
        elif matches:
            name = best.get("filename") or best.get("title") or "file"
            attachments = [{"filename": name, "content_type": mimetypes.guess_type(name)[0] or "application/octet-stream",
                            "content": base64.b64encode(data).decode()}]
            text = f"Here is {name}, from {best.get('folder')}."
            snip = _snippet(best, query=arg)
            if snip:
                text += f"\n\nIt says: \"{snip}\""
            others = [m for m, _ in groups if m is not best and relevant(m, arg)][:3]
            if others:
                text += "\n\nAlso close:\n" + "\n".join(
                    f"- {m.get('title')}, from {_who(m)}, {_day(m.get('received'))}" for m in others)
            result["sent_file"] = best.get("_id")
    else:
        matches, result["reranked"] = gate.memory.find(arg, top_k=12)
        result["matches"] = len(matches)
        text = format_results(arg, matches)
    key = am.AgentMail.idempotency_key(row["agentmail_id"], "owner", verb)
    gate.mail.reply(row["agentmail_id"], gate.cfg.owner_address, text, idempotency_key=key, attachments=attachments,
                    **gate.knit(text, TITLES.get(verb, "Unshakeable"), to_owner=True))
    gate.audit.append("owner_reply", msg=mid, **result)
    return result
