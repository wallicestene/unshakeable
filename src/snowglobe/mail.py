"""Who really sent a message, decided from what AgentMail verified, not from what the mail claims.

- The sender is the single address in From. Display names are ignored, so
  '"jane@acme.example" <evil@x.example>' is evil@x.example, and a From that
  doesn't parse to exactly one address has no sender at all (no reply is possible).
- Reply-To is ignored entirely. A reply only ever goes to that checked From address.
- A sender counts as a contact only when DMARC passed for the From domain and the
  address is on the owner's contact list. Anyone can type a contact's address into From.
"""

from __future__ import annotations

from dataclasses import dataclass
from email.utils import getaddresses
from typing import Any, Mapping, Optional

from .policy import UNKNOWN_SENDER, Message


@dataclass(frozen=True)
class Sender:
    address: Optional[str]  # None when From is missing, empty or holds several addresses
    authenticated: bool  # DMARC passed for the From domain
    contact: Optional[str]  # a contact id, only when authenticated and on the list
    reason: str


def from_address(from_field: Any) -> Optional[str]:
    """The one address in a From field, lowercased, or None if there isn't exactly one."""
    if isinstance(from_field, list):  # some AgentMail samples show a list
        if len(from_field) != 1:
            return None
        from_field = from_field[0]
    if not isinstance(from_field, str) or not from_field.strip():
        return None
    raw = from_field.strip()
    pairs = [a for _, a in getaddresses([raw]) if a]
    if len(pairs) != 1:
        return None
    addr = pairs[0].strip().lower()
    local, at, domain = addr.rpartition("@")
    if not at or not local or "." not in domain or any(c in addr for c in " <>,;\"'()"):
        return None
    # A second "@" is allowed only in a display name, with the real address last in
    # angle brackets: "jane@acme.example" <jane@acme.example> is common and fine.
    # This holds even where a lenient parser would read the field another way.
    if raw.count("@") > 1 and not raw.lower().endswith(f"<{addr}>"):
        return None
    return addr


def identify(msg: Mapping[str, Any], contacts: Mapping[str, str]) -> Sender:
    addr = from_address(msg.get("from", msg.get("from_")))
    if addr is None:
        return Sender(None, False, None, "From is missing or not a single address")
    auth = msg.get("authentication_results") or {}
    domain = addr.rpartition("@")[2]
    dmarc_ok = auth.get("dmarc") == "pass" and (auth.get("dmarc_domain") or "").lower() == domain
    if not dmarc_ok:
        return Sender(addr, False, None, f"DMARC {auth.get('dmarc', 'missing')} for {domain}")
    for cid, caddr in contacts.items():
        if caddr.lower() == addr:
            return Sender(addr, True, cid, "authenticated contact")
    return Sender(addr, True, None, "authenticated, not a contact")


def to_message(msg_id: str, msg: Mapping[str, Any], contacts: Mapping[str, str]) -> tuple[Message, Sender]:
    """The policy's view of an incoming message, with the sender decision behind it."""
    sender = identify(msg, contacts)
    attachments = len(msg.get("attachments") or [])
    message = Message(msg_id, sender.address or UNKNOWN_SENDER, sender.contact, attachments)
    return message, sender
