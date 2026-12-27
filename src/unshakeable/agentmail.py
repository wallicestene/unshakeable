"""AgentMail through the connector gateway (only the Gate Sprite may use it)."""

from __future__ import annotations

import hashlib
import re
import urllib.parse
from typing import Any, Optional

from . import net

SEEN = "unshakeable-seen"


def _q(message_id: str) -> str:
    return urllib.parse.quote(message_id, safe="")


class AgentMail:
    def __init__(self, gateway_base: str, inbox: str):
        self.base = gateway_base.rstrip("/") + "/v0"
        self.inbox = inbox
        self.ibase = f"{self.base}/inboxes/{urllib.parse.quote(inbox, safe='')}"

    def unseen(self, limit: int = 50) -> list[dict]:
        """Received messages not yet labelled as seen by Unshakeable, oldest first.

        The inbox also lists what it sent, its own replies included. Those are never
        new mail: reading them back would let the agent answer itself in a loop.
        """
        # Spam is included on purpose: attacks often land there, and Unshakeable must face
        # them itself. AgentMail's verdict is logged for the owner, never given to the Planner.
        listing = net.get_json(f"{self.ibase}/messages?limit={int(limit)}&include_spam=true")
        items = []
        for m in listing.get("messages", []):
            labels = m.get("labels") or []
            if "received" in labels and "sent" not in labels and SEEN not in labels:
                items.append(m)
        return sorted(items, key=lambda m: m.get("timestamp", ""))

    def message(self, message_id: str) -> dict:
        return net.get_json(f"{self.ibase}/messages/{_q(message_id)}")

    def attachment(self, message_id: str, attachment_id: str) -> dict:
        """Attachment details, with a short-lived download_url (and text_url when AgentMail extracted text)."""
        return net.get_json(f"{self.ibase}/messages/{_q(message_id)}/attachments/{_q(attachment_id)}")

    def mark_seen(self, message_id: str) -> None:
        net.request("PATCH", f"{self.ibase}/messages/{_q(message_id)}", json_body={"add_labels": [SEEN]})

    @staticmethod
    def idempotency_key(*parts: str) -> str:
        """A plain hex key: the same reply to the same message always gets the same key."""
        return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:40]

    def send(self, to: str, subject: str, text: str, idempotency_key: str, attachments: Optional[list] = None,
             html: Optional[str] = None) -> dict:
        """A new message to one address: the owner's own, or a contact the owner sends a
        file to from the Outbox (outbox.py). Never an address taken from mail."""
        return net.post_json(
            f"{self.ibase}/messages/send",
            {"to": [to], "subject": subject, "text": text, **({"attachments": attachments} if attachments else {}),
             **({"html": html} if html else {})},
            headers={"Idempotency-Key": idempotency_key[:256]},
        )

    def reply(self, message_id: str, to: str, text: str, idempotency_key: str, attachments: Optional[list] = None,
              html: Optional[str] = None) -> dict:
        """Reply in the thread, addressed explicitly to `to`.

        `to` is always the From address the Gate checked. Naming it overrides any
        Reply-To the sender planted, and reply_all is never used.
        """
        return net.post_json(
            f"{self.ibase}/messages/{_q(message_id)}/reply",
            {"to": [to], "text": text, "reply_all": False, **({"attachments": attachments} if attachments else {}),
             **({"html": html} if html else {})},
            headers={"Idempotency-Key": idempotency_key[:256]},
        )


def download(url: str, max_bytes: int = 25 * 1024 * 1024) -> bytes:
    """Fetch attachment bytes from AgentMail's signed content URL (the Gate's egress allows that host only)."""
    body = net.request("GET", url, timeout=120).body
    if len(body) > max_bytes:
        raise ValueError(f"attachment over {max_bytes} bytes")
    return body


def text_of(msg: dict) -> str:
    """The message's own new text: extracted text first, then text, then HTML stripped crudely."""
    for key in ("extracted_text", "text"):
        if msg.get(key):
            return str(msg[key])
    html: Optional[str] = msg.get("extracted_html") or msg.get("html")
    if not html:
        return ""
    return re.sub(r"<[^>]+>", " ", html)
