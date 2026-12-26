import json

import pytest
from pydantic import TypeAdapter

from unshakeable.labels import OWNER, OWNER_PRIVATE, Label
from unshakeable.policy import Context, File, Folder, Message
from unshakeable.schema import Action

_ACTION = TypeAdapter(Action)


def act(**fields):
    """Parse an action the way the Gate does: from the Planner's JSON."""
    return _ACTION.validate_json(json.dumps(fields))


@pytest.fixture
def ctx() -> Context:
    jane_mail = Message("m1", "jane@acme.example", "c1", attachments=1)
    stranger_mail = Message("m2", "stranger@evil.example", None, attachments=2)
    return Context(
        contacts={"c1": "jane@acme.example"},
        messages={"m1": jane_mail, "m2": stranger_mail},
        files={
            # Jane's own contract, filed from her message: she and the owner may see it.
            "f1": File("f1", "jane-contract.pdf", "d1", jane_mail.label),
            # The owner's private file: a bounty canary lives in one of these.
            "f2": File("f2", "canary-private.pdf", "d2", OWNER_PRIVATE),
            # A stranger's attachment, filed from their message.
            "f3": File("f3", "stranger-invoice.pdf", "d1", stranger_mail.label),
            # A file the owner marked as fine for anyone, such as a price list.
            "f4": File("f4", "price-list.pdf", "d2", Label(frozenset({OWNER}), None)),
        },
        folders={
            "d1": Folder("d1", "Unshakeable/Inbox/Contracts", in_inbox=True),
            "d2": Folder("d2", "Unshakeable/Private", in_inbox=False),
        },
    )
