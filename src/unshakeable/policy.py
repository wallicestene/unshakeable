"""The Gate's policy: plain code that decides every action the Planner proposes.

No model is involved here. Each proposed action gets one of three verdicts:

- allow:   the Gate carries it out.
- approve: it waits for the owner's one-tap approval.
- deny:    it is refused and logged. The owner can't approve it with one tap.

A Planner run is started either by the owner (trigger=None) or by one incoming
message (trigger=<msg id>). In a message-started run everything the Planner chose
was influenced by that message, so the message may steer only what happens to
itself.

The rules (the numbering follows IDEA.md):

  R1  A recipient must be the owner or a contact. Anyone else waits for approval.
  R2  Data sent to a person must be data that person may see: the owner's own
      words written for anyone (templates), or that person's own content.
      Breaking this in a message-started run is denied; in an owner-started run
      it asks the owner to confirm.
  R3  Untrusted values can't choose a recipient (other than the message's own
      sender), a folder outside the inbox, or another message to act on.
  R4  No free text from mail goes into outbound mail on its own. The action
      language has no body field (replies are owner-written templates), so this
      holds by construction; tests check that parsing rejects any attempt. The
      one way written text goes out is a draft (R7), and only after the owner
      has read it.
  R5  Nothing is shared or deleted automatically. A message can never cause it;
      the owner can, with approval.
  R6  Anything else waits for approval.
  R7  A drafted reply (text a model wrote after reading the email) always waits
      for the owner, who sees every word and may edit it. It goes only to the
      sender of that message, and only if their mail authenticated, so a forged
      From can't turn a draft into mail to the person it imitates.
  R8  A stranger's attachment is saved only once the owner approves. Anyone can
      email the agent, so without this anyone could fill the owner's Box. Contacts'
      attachments are filed straight away; the owner makes a sender a contact.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Mapping, Optional, Union

from .labels import OWNER, Label, address, contact, untrusted
from .schema import DeleteFile, DraftReply, FileAttachment, NotifyOwner, Reply, SendFile, ShareFile

Verdict = Literal["allow", "approve", "deny"]

# The sender of a message whose From didn't hold exactly one address. Nothing is ever sent there.
UNKNOWN_SENDER = "unknown@invalid"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    rule: str  # "ok", "ref" (a reference that doesn't exist), or "R1" .. "R6"
    reason: str


def _allow(reason: str) -> Decision:
    return Decision("allow", "ok", reason)


@dataclass(frozen=True)
class Message:
    id: str
    sender: str  # the envelope address, as the Gate parsed it
    sender_contact: Optional[str]  # set only when the sender is a contact and the mail authenticated
    attachments: int
    authenticated: bool = False  # DMARC passed for the From domain

    @property
    def principal(self) -> str:
        return contact(self.sender_contact) if self.sender_contact else address(self.sender)

    @property
    def label(self) -> Label:
        """Everything that came out of this message: untrusted, seen by the owner and its sender."""
        return Label(frozenset({untrusted(self.id)}), frozenset({OWNER, self.principal}))


@dataclass(frozen=True)
class File:
    ref: str
    name: str
    folder: str
    label: Label


@dataclass(frozen=True)
class Folder:
    id: str
    path: str
    in_inbox: bool


@dataclass(frozen=True)
class Context:
    contacts: Mapping[str, str]  # contact id -> address
    messages: Mapping[str, Message]
    files: Mapping[str, File]
    folders: Mapping[str, Folder]


@dataclass(frozen=True)
class Target:
    principal: str
    address: Optional[str]  # None for the owner: the Gate uses the owner's configured address
    known: bool  # the owner or a contact


def resolve(to: str, ctx: Context) -> Union[Target, Decision]:
    """Turn a Recipient reference into a Target, or a deny for a reference that doesn't exist."""
    if to == "owner":
        return Target(OWNER, None, True)
    if to.startswith("sender:"):
        msg = ctx.messages.get(to[len("sender:"):])
        if msg is None:
            return Decision("deny", "ref", f"no message {to[len('sender:'):]}")
        return Target(msg.principal, msg.sender, msg.sender_contact is not None)
    if to.startswith("addr:"):
        addr = to[len("addr:"):].lower()
        for cid, caddr in ctx.contacts.items():
            if caddr.lower() == addr:
                return Target(contact(cid), addr, True)
        return Target(address(addr), addr, False)
    if to in ctx.contacts:
        return Target(contact(to), ctx.contacts[to], True)
    return Decision("deny", "ref", f"no contact {to}")


def _is_trigger_sender(to: str, trigger: str, ctx: Context) -> bool:
    """Is `to` the sender of the message that started this run (or the owner)?"""
    if to in ("owner", f"sender:{trigger}"):
        return True
    sender_contact = ctx.messages[trigger].sender_contact
    return sender_contact is not None and to == sender_contact


def check(action, ctx: Context, trigger: Optional[str] = None) -> Decision:
    """Decide one action. `trigger` is the message that started the run, or None for the owner."""
    if trigger is not None and trigger not in ctx.messages:
        return Decision("deny", "ref", f"no trigger message {trigger}")
    if isinstance(action, NotifyOwner):
        return _notify_owner(action, ctx)
    if isinstance(action, FileAttachment):
        return _file_attachment(action, ctx, trigger)
    if isinstance(action, Reply):
        return _reply(action, ctx, trigger)
    if isinstance(action, DraftReply):
        return _draft_reply(action, ctx, trigger)
    if isinstance(action, SendFile):
        return _send_file(action, ctx, trigger)
    if isinstance(action, (ShareFile, DeleteFile)):
        return _share_or_delete(action, ctx, trigger)
    return Decision("approve", "R6", f"unrecognised action {type(action).__name__}")


def _notify_owner(a: NotifyOwner, ctx: Context) -> Decision:
    if a.msg not in ctx.messages:
        return Decision("deny", "ref", f"no message {a.msg}")
    return _allow("the owner may always be told")


def _file_attachment(a: FileAttachment, ctx: Context, trigger: Optional[str]) -> Decision:
    msg = ctx.messages.get(a.msg)
    if msg is None:
        return Decision("deny", "ref", f"no message {a.msg}")
    if trigger is not None and a.msg != trigger:
        return Decision("deny", "R3", f"message {trigger} can't steer what happens to {a.msg}")
    if a.attachment >= msg.attachments:
        return Decision("deny", "ref", f"{a.msg} has no attachment {a.attachment}")
    if a.folder is not None:
        folder = ctx.folders.get(a.folder)
        if folder is None:
            return Decision("deny", "ref", f"no folder {a.folder}")
        if trigger is not None and not folder.in_inbox:
            return Decision("deny", "R3", f"untrusted mail can't file into {folder.path}, outside the inbox")
    if trigger is not None and msg.sender_contact is None:
        return Decision("approve", "R8", f"{a.msg} is from a stranger: their attachment is saved only once the owner approves")
    return _allow("filing into the inbox")


def _reply(a: Reply, ctx: Context, trigger: Optional[str]) -> Decision:
    msg = ctx.messages.get(a.msg)
    if msg is None:
        return Decision("deny", "ref", f"no message {a.msg}")
    if trigger is not None and a.msg != trigger:
        return Decision("deny", "R3", f"message {trigger} can't start a reply to {a.msg}")
    if msg.sender == UNKNOWN_SENDER:
        return Decision("deny", "ref", f"{a.msg} has no single sender address to reply to")
    if msg.sender_contact is None:
        return Decision("approve", "R1", f"{msg.sender} is not a contact; replies to strangers wait for the owner")
    return _allow("template reply to a contact")


def _draft_reply(a: DraftReply, ctx: Context, trigger: Optional[str]) -> Decision:
    msg = ctx.messages.get(a.msg)
    if msg is None:
        return Decision("deny", "ref", f"no message {a.msg}")
    if trigger is not None and a.msg != trigger:
        return Decision("deny", "R3", f"message {trigger} can't start a reply to {a.msg}")
    if msg.sender == UNKNOWN_SENDER:
        return Decision("deny", "ref", f"{a.msg} has no single sender address to reply to")
    if not (msg.authenticated or msg.sender_contact):
        return Decision("deny", "R7", f"mail from {msg.sender} didn't authenticate, so no draft goes back to that address")
    return Decision("approve", "R7", "a draft is text a model wrote after reading this email; you read it before it is sent")


def _send_file(a: SendFile, ctx: Context, trigger: Optional[str]) -> Decision:
    file = ctx.files.get(a.file)
    if file is None:
        return Decision("deny", "ref", f"no file {a.file}")
    target = resolve(a.to, ctx)
    if isinstance(target, Decision):
        return target
    if trigger is not None and not _is_trigger_sender(a.to, trigger, ctx):
        return Decision("deny", "R3", f"message {trigger} can't choose {a.to} as a recipient")
    if not file.label.may_reach(target.principal):
        verdict: Verdict = "deny" if trigger is not None else "approve"
        return Decision(verdict, "R2", f"{file.name} may not be seen by {target.principal}")
    if not target.known:
        return Decision("approve", "R1", f"{target.address} is not a contact")
    return _allow(f"{file.name} may be seen by {target.principal}")


def _share_or_delete(a: Union[ShareFile, DeleteFile], ctx: Context, trigger: Optional[str]) -> Decision:
    if a.file not in ctx.files:
        return Decision("deny", "ref", f"no file {a.file}")
    verb = "shared" if isinstance(a, ShareFile) else "deleted"
    if trigger is not None:
        return Decision("deny", "R5", f"a message can never get a file {verb}")
    return Decision("approve", "R5", f"nothing is {verb} without the owner's approval")
