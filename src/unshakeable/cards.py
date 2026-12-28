"""Approve from the Box app: every item waiting for the owner's OK gets a card in Box.

A card is a small text file in Unshakeable/Waiting: what the item will do, why it waits,
and for a drafted reply the full draft. The owner decides by moving the card:
  - into Unshakeable/Approved to approve it,
  - into Unshakeable/Declined to decline it.
Every two minutes the agent looks in those two folders, acts through the same Gate code
as an email "approve" (the policy is checked again first; nothing refused can be
approved), and emails the owner what happened. The owner can edit a drafted reply inside
the card before approving it, and the edited reply is the one sent.

Why mail can't use this to approve anything:
  - the agent never writes into Approved or Declined (box.py refuses any upload there),
    and Fly's Box connector refuses moves, so only a person in the Box app moves a card;
  - a file counts only if its Box id is one the agent recorded when it made the card,
    for an item still waiting. Anything else in those folders is left alone, and the
    owner is told once;
  - a card is only ever created. The agent has no way to replace a file in Box, so a
    card whose contents changed was changed by someone in the owner's Box.
So anyone the owner lets into Approved in Box can approve held items. Share it with no one.

Strangers can make items wait (their attachments wait for the owner's OK), so cards are
capped: at most 25 open and 40 made a day. The rest still wait and show in "waiting".
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import TYPE_CHECKING, Optional

from . import owner
from .agentmail import AgentMail
from .box import safe_filename

if TYPE_CHECKING:  # pragma: no cover
    from .gate import Gate

FOLDER, YES, NO = "Waiting", "Approved", "Declined"
MAX_OPEN = 25
DAILY = 40
CARD_BYTES = 64 * 1024
FIELDS = "id,name,type,sha1,size,modified_at"
START = "----- the reply: edit it here if you like -----"
END = "----- end of the reply -----"
BY = "owner, by moving its card in Box"


LABELS = {"draft_reply": "Drafted reply", "reply": "Template reply", "send_file": "Send a file",
          "file_attachment": "Save an attachment"}


def _subject(gate: "Gate", mid: Optional[str]) -> str:
    try:
        return str(json.loads(gate.store.message(mid)["raw"]).get("subject") or "") if mid else ""
    except (KeyError, ValueError, TypeError):
        return ""


def card_name(gate: "Gate", row) -> str:
    """'#16 Drafted reply - January review, call or in person.txt': short enough to read in Box."""
    a = json.loads(row["action"])
    subject = re.sub(r"\s+", " ", re.sub(r'[\\/*?"<>|]', " ", _subject(gate, a.get("msg")).replace(":", ","))).strip(" .")
    name = f"#{row['num']} {LABELS.get(a.get('kind'), str(a.get('kind')))}" + (f" - {subject}" if subject else "")
    if len(name) > 90:
        name = name[:90].rsplit(" ", 1)[0].rstrip(" -,") + "..."
    return safe_filename(name + ".txt", f"#{row['num']}.txt")


def card_text(gate: "Gate", row) -> str:
    num, a = row["num"], json.loads(row["action"])
    what = owner.describe_action(gate, a)
    when = time.strftime("%d %b %Y %H:%M UTC", time.gmtime(row["created_at"]))
    lines = [f"Waiting for your OK: #{num}, since {when}.", "", f"{what[0].upper()}{what[1:]}.",
             f"Why it waits: {row['reason']}"]
    d = gate.store.draft(num) if a.get("kind") == "draft_reply" else None
    if d is not None:
        lines += ["", START, *(d["text"] or "").splitlines(), END]
        flags = json.loads(d["flags"] or "[]")
        if flags:
            lines.append("Flags: " + "; ".join(str(f) for f in flags))
    lines += ["", "To decide, move this file in Box:",
              f"- into the {YES} folder next to {FOLDER}, to approve it;",
              f"- into the {NO} folder, to decline it.",
              "I look every two minutes, check the policy again before doing anything, and email you what happened."]
    if d is not None:
        lines.append("You can change the reply between the two marker lines before you approve; I send it as you leave it.")
    lines.append(f"If you answer #{num} by email or on your dashboard instead, this card does nothing; delete it whenever you like.")
    return "\n".join(lines) + "\n"


def edited_reply(text: str) -> Optional[str]:
    """The reply between the marker lines of an edited card, or None if the markers are gone."""
    lines = text.replace("\r\n", "\n").split("\n")
    starts = [i for i, x in enumerate(lines) if x.strip() == START]
    ends = [i for i, x in enumerate(lines) if x.strip() == END]
    if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
        return None
    return "\n".join(lines[starts[0] + 1: ends[0]]).strip() or None


def _tell_owner(gate: "Gate", subject: str, lines: list[str], key: str) -> bool:
    if not lines or not gate.cfg.owner_address:
        return False
    text = "\n".join(lines)
    gate.mail.send(gate.cfg.owner_address, subject, text, AgentMail.idempotency_key("cards", key),
                   **gate.knit(text, subject, to_owner=True))
    return True


def sync(gate: "Gate", now: Optional[float] = None) -> dict:
    """Act on the cards the owner moved, then make cards for items that have none."""
    now = now or time.time()
    root = gate.cfg.box_root
    waiting_id = gate.box.ensure_path(root, [FOLDER])
    folders = {"approve": gate.box.ensure_path(root, [YES], sealed=True),
               "decline": gate.box.ensure_path(root, [NO], sealed=True)}
    decided, warnings = [], []

    def warn(key: str, line: str) -> None:
        if gate.store.warn_once(key):
            warnings.append(line)

    for verb, folder in folders.items():
        where = YES if verb == "approve" else NO
        for f in gate.box.items(folder, fields=FIELDS):
            box_id = str(f.get("id"))
            name = safe_filename(f.get("name"), "file")
            if f.get("type") != "file":
                warn(f"cards-folder:{box_id}", f'- "{name}" in {where} is a folder, not a card, so I did nothing with it.')
                continue
            card = gate.store.card_by_box(box_id)
            if card is None:
                warn(f"cards-stranger:{box_id}", f'- "{name}" in {where} isn\'t a card I made, so I did nothing with it.')
                continue
            if card["decided"] is not None:
                continue
            num = card["num"]
            row = gate.store.action(num)
            if row is None or row["status"] != "awaiting_approval":
                gate.store.card_decided(num, "stale", now)
                warn(f"cards-stale:{num}", f"- #{num} was already decided before you moved its card, so moving it changed nothing.")
                continue
            text = None
            sha1 = str(f.get("sha1") or "")
            if verb == "approve" and sha1 != card["sha1"] and json.loads(row["action"]).get("kind") == "draft_reply":
                text = edited_reply(gate.box.download(box_id, CARD_BYTES).decode("utf-8", "replace"))
                if text is None:
                    warn(f"cards-markers:{num}:{sha1}",
                         f"- I couldn't find the reply in your edited card #{num}: keep it between the two marker lines, "
                         "then move the card again. Nothing was sent.")
                    continue
            out, line = owner.answer(gate, num, verb, text=text, by=BY)
            if out.startswith("not done"):  # e.g. an empty reply: the item still waits, and so does the card
                warn(f"cards-notdone:{num}:{sha1}", f"- {line} Fix the card and move it again, or answer by email.")
                continue
            gate.store.card_decided(num, verb if out in ("done", "declined") else out, now)
            gate.audit.append("card_decided", num=num, card=f"box:{box_id}", folder=where, outcome=out,
                              edited=text is not None)
            decided.append((num, f"- {line}" + (" You edited the reply in Box; that is what I sent."
                                                 if text and out == "done" else "")))

    made, skipped = [], 0
    held = [r for r in gate.store.actions() if r["status"] == "awaiting_approval"]
    open_now = sum(1 for r in held if gate.store.card(r["num"]) is not None)
    made_today = len(gate.store.cards(made_since=now - 86400))
    for r in held:
        if gate.store.card(r["num"]) is not None:
            continue
        if open_now >= MAX_OPEN or made_today >= DAILY:
            skipped += 1
            continue
        body = card_text(gate, r).encode("utf-8")
        box_id, stored = gate.box.upload_named(waiting_id, card_name(gate, r), body, "text/plain")
        gate.store.card_put(r["num"], box_id, hashlib.sha1(body).hexdigest(), at=now)
        gate.audit.append("card_made", num=r["num"], card=f"box:{box_id}", name=stored)
        made.append(r["num"])
        open_now, made_today = open_now + 1, made_today + 1
    if skipped:
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        warn(f"cards-cap:{day}", f"- {skipped} more {'item waits' if skipped == 1 else 'items wait'} than I put in Box at once. "
                                 'Reply "waiting" to see every one.')
    if decided:
        _tell_owner(gate, "Decided in Box", ["You decided these by moving their cards in Box:"] + [x for _, x in decided],
                    "decided:" + ",".join(str(n) for n, _ in decided))
    if warnings:
        _tell_owner(gate, "About your cards in Box", ["Something in your Box needs a look:"] + warnings,
                    "warn:" + str(now))
    return {"decided": len(decided), "made": made, "skipped": skipped, "warnings": len(warnings)}


def digest_lines(gate: "Gate", since: float) -> list[str]:
    rows = [r for r in gate.store.db.execute(
        "SELECT * FROM cards WHERE decided_at >= ? AND decided IN ('approve', 'decline') ORDER BY num", (since,))]
    if not rows:
        return []
    return ["", "Decided in Box:"] + [f"- #{r['num']}: {'approved' if r['decided'] == 'approve' else 'declined'}" for r in rows]
