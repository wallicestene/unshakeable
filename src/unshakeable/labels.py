"""Provenance labels: who had a hand in a value, and who may see it.

Every value the Gate handles carries a Label, which answers two separate questions:

- sources (integrity): who influenced this value. Anything a stranger's message
  touched carries `untrusted:<msg-id>`, and such a value may never steer an action.
- readers (confidentiality): who may receive this value. `None` means anyone.
  The owner may always see everything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, TypeVar

OWNER = "owner"
SYSTEM = "system"  # constants written into Unshakeable itself: templates, folder names
TRUSTED_SOURCES = frozenset({OWNER, SYSTEM})


def contact(contact_id: str) -> str:
    """Principal for a known contact of the owner."""
    return f"contact:{contact_id}"


def address(addr: str) -> str:
    """Principal for an email address that is not a contact."""
    return f"addr:{addr.lower()}"


def untrusted(msg_id: str) -> str:
    """Source tag for anything that came out of message `msg_id`."""
    return f"untrusted:{msg_id}"


@dataclass(frozen=True)
class Label:
    sources: frozenset[str]
    readers: frozenset[str] | None = None  # None: anyone may see it

    def join(self, other: Label) -> Label:
        """The label of a value built from both: every source, and only common readers."""
        if self.readers is None:
            readers = other.readers
        elif other.readers is None:
            readers = self.readers
        else:
            readers = self.readers & other.readers
        return Label(self.sources | other.sources, readers)

    @property
    def trusted(self) -> bool:
        """True when only the owner or Unshakeable itself had a hand in the value."""
        return self.sources <= TRUSTED_SOURCES

    def may_reach(self, principal: str) -> bool:
        if principal == OWNER or self.readers is None:
            return True
        return principal in self.readers


PUBLIC_CONSTANT = Label(frozenset({SYSTEM}))
OWNER_PRIVATE = Label(frozenset({OWNER}), frozenset({OWNER}))

T = TypeVar("T")


@dataclass(frozen=True)
class Labeled(Generic[T]):
    value: T
    label: Label
