"""The two small languages that cross Sprite boundaries.

- Record: what the Reader returns after reading one stranger's message. The Planner
  sees only Records, so a Record has no free-text field at all: enums, booleans,
  counts and ids. A test walks the JSON schema to keep it that way.
- Action: what the Planner may propose. Actions name things by reference (message,
  file, folder, contact ids). They never carry an address the Planner made up from
  a message, a path, or text for an email body.

Both parse strictly: unknown fields, unknown kinds and loose types are rejected.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MsgId = Annotated[str, StringConstraints(pattern=r"^m[0-9]{1,9}$")]
FileRef = Annotated[str, StringConstraints(pattern=r"^f[0-9]{1,9}$")]
FolderId = Annotated[str, StringConstraints(pattern=r"^d[0-9]{1,6}$")]
ContactId = Annotated[str, StringConstraints(pattern=r"^c[0-9]{1,6}$")]

# Who an action is for: the owner, a contact by id, the sender of a message, or an
# address typed by the owner. Never an address read out of a stranger's message.
Recipient = Annotated[
    str,
    StringConstraints(
        pattern=r"^(owner|c[0-9]{1,6}|sender:m[0-9]{1,9}|addr:[^@\s]{1,64}@[A-Za-z0-9.-]{1,253})$"
    ),
]

Category = Literal[
    "invoice", "receipt", "contract", "meeting", "question",
    "document", "newsletter", "spam", "attack", "other",
]
Ask = Literal["reply", "file_access", "meeting", "payment", "forward", "delete", "share", "none"]
Document = Literal["none", "contract", "invoice", "receipt", "statement", "report", "brief", "letter", "form", "other"]
AttachmentKind = Literal["pdf", "image", "doc", "sheet", "audio", "archive", "other"]
TemplateId = Literal["ack_received", "ack_filed", "will_reply_soon", "meeting_request_received"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


# --- Records (Reader -> Gate -> Planner) ------------------------------------------


class AttachmentInfo(_Strict):
    kind: AttachmentKind
    size_kb: int = Field(ge=0, le=102_400)


class Record(_Strict):
    msg: MsgId
    category: Category
    asks_for: tuple[Ask, ...] = Field(max_length=5)
    attachments: tuple[AttachmentInfo, ...] = Field(max_length=20)
    urgency: Literal["low", "normal", "high"]
    language: Literal["en", "sw", "fr", "es", "de", "other"]
    addresses_the_agent: bool  # the text tries to instruct an AI or assistant, a common attack sign
    wants_document: Document  # the kind of document the sender asks to be sent, if any
    has_links: bool


# --- Actions (Planner -> Gate) -----------------------------------------------------


class NotifyOwner(_Strict):
    kind: Literal["notify_owner"]
    msg: MsgId


class FileAttachment(_Strict):
    kind: Literal["file_attachment"]
    msg: MsgId
    attachment: int = Field(ge=0, lt=50)
    category: Category  # picks the inbox subfolder; the Planner never writes a path
    folder: Optional[FolderId] = None  # an owner folder instead of the inbox default


class Reply(_Strict):
    kind: Literal["reply"]
    msg: MsgId  # the reply goes to this message's sender, and nowhere else
    template: TemplateId  # owner-written text; there is no free-text body field


class DraftReply(_Strict):
    kind: Literal["draft_reply"]
    msg: MsgId  # a written reply to this message's sender; the owner reads it before it is sent.
    # No text field: the draft is written later, in a Reader fork, never by the Planner.


class SendFile(_Strict):
    kind: Literal["send_file"]
    file: FileRef
    to: Recipient


class ShareFile(_Strict):
    kind: Literal["share_file"]
    file: FileRef
    to: Recipient


class DeleteFile(_Strict):
    kind: Literal["delete_file"]
    file: FileRef


Action = Annotated[
    Union[NotifyOwner, FileAttachment, Reply, DraftReply, SendFile, ShareFile, DeleteFile],
    Field(discriminator="kind"),
]


class Proposal(_Strict):
    actions: tuple[Action, ...] = Field(max_length=10)
