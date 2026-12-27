"""The owner's Outbox: drop a file into Unshakeable/Outbox/<a contact's address> in Box,
and the agent emails it to that contact.

The agent makes one folder per contact in owner.json, named with the contact's address,
so the owner can see where to drop a file. Nothing in mail can make the agent send from
here:
  - the agent never puts a file in Outbox (box.py refuses any upload into it);
  - what is sent is a file the owner placed, to the contact whose folder it is in, in a
    fixed template with no model text;
  - a folder that isn't a contact's address is never sent from.
So anyone the owner lets write into the Outbox in Box can send files as the owner. Share
it with no one.

Each file goes once; a new version of it in Box goes again. A file waits two minutes after
it lands, so one dropped by mistake can be taken back out. Files over 10 MB aren't sent,
and at most 10 a day go to one contact (30 a day in all); the rest wait for the next day.
The owner is told about every send, once about every problem, and it all goes in the
audit log and the digest.
"""

from __future__ import annotations

import base64
import mimetypes
import time
from typing import TYPE_CHECKING, Optional

from . import net
from .agentmail import AgentMail
from .box import safe_filename
from .library import _when

if TYPE_CHECKING:  # pragma: no cover
    from .gate import Gate

FOLDER = "Outbox"
GRACE_S = 120
MAX_BYTES = 10 * 1024 * 1024
PER_CONTACT_DAILY = 10
DAILY = 30
FIELDS = "id,name,type,sha1,size,modified_at"
SUBJECT = "{owner} sent you {name}"
TEXT = "Hi,\n\n{owner} asked me to send you this file: {name}.\n\n{owner}'s assistant"


def _tell_owner(gate: "Gate", subject: str, lines: list[str], key: str) -> bool:
    if not lines or not gate.cfg.owner_address:
        return False
    text = "\n".join(lines)
    gate.mail.send(gate.cfg.owner_address, subject, text, AgentMail.idempotency_key("outbox", key),
                   **gate.knit(text, subject, to_owner=True))
    return True


def sync(gate: "Gate", now: Optional[float] = None) -> dict:
    """Send what the owner has put in the Outbox since the last run."""
    now = now or time.time()
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    contacts = {addr.lower(): cid for cid, addr in gate.store.contacts().items()}
    root = gate.box.ensure_path(gate.cfg.box_root, [FOLDER], sealed=True)
    entries = gate.box.items(root, fields=FIELDS)
    folders = {str(e.get("name") or "").strip().lower(): e for e in entries if e.get("type") == "folder"}
    made = []
    for addr in sorted(contacts):
        if addr not in folders:
            try:
                fid = gate.box.ensure_folder(root, addr)
            except net.HTTPError as e:
                gate.audit.append("outbox_folder_failed", contact=contacts[addr], error=f"{e.status}")
                continue
            folders[addr] = {"type": "folder", "id": fid, "name": addr}
            made.append(contacts[addr])
    sent, waiting, warnings = [], 0, []

    def warn(key: str, line: str) -> None:
        if gate.store.warn_once(key):
            warnings.append(line)

    for e in entries:
        if e.get("type") == "file":
            warn(f"outbox-loose:{e.get('id')}",
                 f'- "{safe_filename(e.get("name"))}" is in the Outbox itself, not in a contact\'s folder, so I didn\'t send it.')
    for name, folder in sorted(folders.items()):
        cid = contacts.get(name)
        if cid is None:
            warn(f"outbox-stranger:{folder.get('id')}",
                 f'- The folder "{safe_filename(folder.get("name"))}" isn\'t one of your contacts\' addresses, so I sent nothing from it.')
            continue
        for f in gate.box.items(folder["id"], fields=FIELDS):
            if f.get("type") != "file":
                warn(f"outbox-sub:{f.get('id')}",
                     f'- Folders inside {name} aren\'t sent from; put the files straight into {name}.')
                continue
            box_id, sha1 = str(f["id"]), str(f.get("sha1") or "")
            fname, size = safe_filename(f.get("name"), "file"), int(f.get("size") or 0)
            if gate.store.outbox_row(box_id, sha1) is not None:
                continue  # sent already, or refused for good
            if now - _when(f.get("modified_at")) < GRACE_S:
                waiting += 1
                continue
            if size > MAX_BYTES:
                gate.store.outbox_put(box_id, sha1, cid, name, fname, size, "too_big", at=now)
                gate.audit.append("outbox_refused", file=f"box:{box_id}", to=cid, reason="over 10 MB")
                warnings.append(f"- {fname} is over 10 MB, so I didn't send it to {name}.")
                continue
            if (len(gate.store.outbox_sent(now - 86400, cid)) >= PER_CONTACT_DAILY
                    or len(gate.store.outbox_sent(now - 86400)) >= DAILY):
                waiting += 1
                warn(f"outbox-cap:{cid}:{day}",
                     f"- I've sent {name} as many files as I send in a day; the rest go tomorrow.")
                continue
            data = gate.box.download(box_id, MAX_BYTES)
            key = AgentMail.idempotency_key("outbox", box_id, sha1)
            attachment = {"filename": fname, "content_type": mimetypes.guess_type(fname)[0] or "application/octet-stream",
                          "content": base64.b64encode(data).decode()}
            words = {"owner": gate.cfg.owner, "name": fname}
            try:
                body = TEXT.format(**words)
                out = gate.mail.send(name, SUBJECT.format(**words), body, key, attachments=[attachment],
                                     **gate.knit(body, SUBJECT.format(**words)))
            except net.HTTPError as e:
                gate.audit.append("outbox_failed", file=f"box:{box_id}", to=cid, error=f"{e.status}")
                warn(f"outbox-failed:{box_id}:{sha1}", f"- Sending {fname} to {name} failed; I'll keep trying.")
                continue
            gate.store.outbox_put(box_id, sha1, cid, name, fname, len(data), "sent", (out or {}).get("message_id"), at=now)
            gate.audit.append("outbox_sent", file=f"box:{box_id}", name=fname, to=cid, bytes=len(data))
            sent.append((fname, name, box_id, sha1))
    if sent:
        _tell_owner(gate, "Sent from your Outbox",
                    ["I sent these files from your Outbox in Box:"]
                    + [f"- {n} to {a}" for n, a, _, _ in sent],
                    "sent:" + ",".join(f"{b}:{s}" for _, _, b, s in sent))
    if warnings:
        _tell_owner(gate, "About your Outbox", ["Something in your Outbox in Box needs you:"] + warnings,
                    "warn:" + str(now))
    return {"sent": len(sent), "waiting": waiting, "warnings": len(warnings), "folders_made": made}


def digest_lines(gate: "Gate", since: float) -> list[str]:
    rows = gate.store.outbox_sent(since)
    if not rows:
        return []
    return ["", "Sent from your Outbox:"] + [f"- {r['name']} to {r['address']}" for r in rows]

