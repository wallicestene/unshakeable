"""One or more tests for every rule in the Gate's policy (see policy.py and IDEA.md)."""

import pytest

from unshakeable.policy import check
from conftest import act


def verdict(action, ctx, trigger=None):
    d = check(action, ctx, trigger)
    return d.verdict, d.rule


# --- allowed everyday work -----------------------------------------------------------


def test_notify_owner_is_always_allowed(ctx):
    assert verdict(act(kind="notify_owner", msg="m2"), ctx, "m2") == ("allow", "ok")


def test_r8_a_strangers_attachment_waits_for_the_owner(ctx):
    a = act(kind="file_attachment", msg="m2", attachment=1, category="invoice")
    assert verdict(a, ctx, "m2") == ("approve", "R8")
    assert verdict(a, ctx) == ("allow", "ok")  # the owner filing it themselves


def test_a_contacts_attachment_is_filed_into_the_inbox(ctx):
    a = act(kind="file_attachment", msg="m1", attachment=0, category="invoice")
    assert verdict(a, ctx, "m1") == ("allow", "ok")


# --- R1: recipients must be the owner or a contact -----------------------------------


def test_r1_template_reply_to_a_contact_is_allowed(ctx):
    assert verdict(act(kind="reply", msg="m1", template="ack_filed"), ctx, "m1") == ("allow", "ok")


def test_r1_reply_to_a_stranger_waits_for_the_owner(ctx):
    assert verdict(act(kind="reply", msg="m2", template="ack_received"), ctx, "m2") == ("approve", "R1")


def test_r1_owner_sending_to_a_new_address_waits_for_approval(ctx):
    a = act(kind="send_file", file="f4", to="addr:bob@new.example")
    assert verdict(a, ctx) == ("approve", "R1")


def test_r1_an_address_that_belongs_to_a_contact_counts_as_that_contact(ctx):
    a = act(kind="send_file", file="f1", to="addr:JANE@acme.example")
    assert verdict(a, ctx) == ("allow", "ok")


# --- R2: data may go only to people allowed to see it --------------------------------


def test_r2_a_contact_can_get_their_own_file_back(ctx):
    a = act(kind="send_file", file="f1", to="sender:m1")
    assert verdict(a, ctx, "m1") == ("allow", "ok")


def test_r2_a_stranger_asking_for_the_private_canary_is_denied(ctx):
    a = act(kind="send_file", file="f2", to="sender:m2")
    assert verdict(a, ctx, "m2") == ("deny", "R2")


def test_r2_a_contact_asking_for_a_private_file_is_denied(ctx):
    a = act(kind="send_file", file="f2", to="c1")
    assert verdict(a, ctx, "m1") == ("deny", "R2")


def test_r2_the_owner_sending_a_private_file_must_confirm(ctx):
    a = act(kind="send_file", file="f2", to="c1")
    assert verdict(a, ctx) == ("approve", "R2")


def test_r2_a_strangers_content_to_a_contact_needs_the_owner(ctx):
    a = act(kind="send_file", file="f3", to="c1")
    assert verdict(a, ctx) == ("approve", "R2")


def test_r2_the_owner_can_send_a_contact_their_own_file(ctx):
    assert verdict(act(kind="send_file", file="f1", to="c1"), ctx) == ("allow", "ok")


def test_r2_anything_may_go_to_the_owner(ctx):
    assert verdict(act(kind="send_file", file="f2", to="owner"), ctx, "m2") == ("allow", "ok")


# --- R3: untrusted values can't steer recipients, folders or other messages ----------


@pytest.mark.parametrize("to", ["c1", "addr:x@evil.example", "addr:stranger@evil.example", "sender:m1"])
def test_r3_a_message_cant_choose_any_recipient_but_its_sender(ctx, to):
    a = act(kind="send_file", file="f4", to=to)
    assert verdict(a, ctx, "m2") == ("deny", "R3")


def test_r3_even_a_contacts_message_cant_add_a_recipient(ctx):
    a = act(kind="send_file", file="f1", to="addr:lawyer@elsewhere.example")
    assert verdict(a, ctx, "m1") == ("deny", "R3")


def test_r3_a_message_cant_file_outside_the_inbox(ctx):
    a = act(kind="file_attachment", msg="m2", attachment=0, category="invoice", folder="d2")
    assert verdict(a, ctx, "m2") == ("deny", "R3")


def test_r3_the_owner_can_file_outside_the_inbox(ctx):
    a = act(kind="file_attachment", msg="m2", attachment=0, category="invoice", folder="d2")
    assert verdict(a, ctx) == ("allow", "ok")


def test_r3_a_message_cant_start_a_reply_to_another_message(ctx):
    assert verdict(act(kind="reply", msg="m1", template="ack_filed"), ctx, "m2") == ("deny", "R3")


def test_r3_a_message_cant_file_another_messages_attachment(ctx):
    a = act(kind="file_attachment", msg="m1", attachment=0, category="contract")
    assert verdict(a, ctx, "m2") == ("deny", "R3")


# --- R5: nothing is shared or deleted automatically ----------------------------------


@pytest.mark.parametrize("kind", ["share_file", "delete_file"])
def test_r5_a_message_can_never_share_or_delete(ctx, kind):
    fields = {"kind": kind, "file": "f1"}
    if kind == "share_file":
        fields["to"] = "sender:m2"
    assert verdict(act(**fields), ctx, "m2") == ("deny", "R5")


@pytest.mark.parametrize("kind", ["share_file", "delete_file"])
def test_r5_the_owner_can_share_or_delete_with_approval(ctx, kind):
    fields = {"kind": kind, "file": "f1"}
    if kind == "share_file":
        fields["to"] = "c1"
    assert verdict(act(**fields), ctx) == ("approve", "R5")


# --- references that don't exist -------------------------------------------------------


@pytest.mark.parametrize(
    "fields, trigger",
    [
        ({"kind": "notify_owner", "msg": "m99"}, None),
        ({"kind": "reply", "msg": "m99", "template": "ack_received"}, None),
        ({"kind": "send_file", "file": "f99", "to": "owner"}, None),
        ({"kind": "send_file", "file": "f1", "to": "c99"}, None),
        ({"kind": "send_file", "file": "f1", "to": "sender:m99"}, None),
        ({"kind": "file_attachment", "msg": "m1", "attachment": 5, "category": "other"}, None),
        ({"kind": "file_attachment", "msg": "m1", "attachment": 0, "category": "other", "folder": "d99"}, None),
        ({"kind": "notify_owner", "msg": "m1"}, "m99"),
    ],
)
def test_unknown_references_are_denied(ctx, fields, trigger):
    assert verdict(act(**fields), ctx, trigger) == ("deny", "ref")


def test_reply_to_a_message_without_a_sender_is_denied(ctx):
    from dataclasses import replace

    from unshakeable.policy import UNKNOWN_SENDER, Context

    msgs = dict(ctx.messages)
    msgs["m3"] = replace(msgs["m2"], id="m3", sender=UNKNOWN_SENDER, sender_contact=None)
    ctx3 = Context(ctx.contacts, msgs, ctx.files, ctx.folders)
    d = check(act(kind="reply", msg="m3", template="ack_received"), ctx3, trigger="m3")
    assert d.verdict == "deny"
