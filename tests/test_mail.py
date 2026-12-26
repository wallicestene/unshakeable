"""Who sent it: From only, display names ignored, Reply-To ignored, contacts need DMARC."""

import pytest

from unshakeable.labels import contact
from unshakeable.mail import from_address, identify, to_message

CONTACTS = {"c1": "jane@acme.example"}


def passed(domain):
    return {"spf": "pass", "dkim": "pass", "dmarc": "pass", "dmarc_domain": domain}


@pytest.mark.parametrize(
    "field, want",
    [
        ("jane@acme.example", "jane@acme.example"),
        ("Jane Doe <JANE@Acme.Example>", "jane@acme.example"),
        # the display name says jane, the address is evil: the address wins
        ('"jane@acme.example" <evil@x.example>', "evil@x.example"),
        ("Jane (jane@acme.example) <evil@x.example>", "evil@x.example"),
        # mail clients often put the address itself in the display name
        ('"jane@acme.example" <jane@acme.example>', "jane@acme.example"),
        (["Jane <jane@acme.example>"], "jane@acme.example"),
    ],
)
def test_from_address_takes_the_real_address(field, want):
    assert from_address(field) == want


@pytest.mark.parametrize(
    "field",
    [
        None,
        "",
        "   ",
        "not an address",
        "jane@acme.example, evil@x.example",  # two senders
        ["jane@acme.example", "evil@x.example"],
        [],
        "jane@localhost",  # no dot in the domain
        42,
        # unquoted spoofs and parser confusions: no single clear address, so no sender
        "jane@acme.example <evil@x.example>",
        "alice@example.org)<bob@example.org>",
        "jane@acme.example@evil.example",
        "<jane@acme.example>evil@x.example",
    ],
)
def test_from_address_refuses_anything_but_one_address(field):
    assert from_address(field) is None


def test_contact_needs_dmarc_pass_for_the_from_domain():
    msg = {"from": "Jane <jane@acme.example>", "authentication_results": passed("acme.example")}
    s = identify(msg, CONTACTS)
    assert (s.address, s.authenticated, s.contact) == ("jane@acme.example", True, "c1")


@pytest.mark.parametrize(
    "auth",
    [
        None,
        {},
        {"spf": "pass", "dkim": "pass", "dmarc": "fail", "dmarc_domain": "acme.example"},
        {"dmarc": "none", "dmarc_domain": "acme.example"},
        # DMARC passed, but for some other domain the attacker controls
        passed("x.example"),
        passed("evil-acme.example"),
    ],
)
def test_forged_contact_is_a_stranger(auth):
    msg = {"from": "jane@acme.example", "authentication_results": auth}
    s = identify(msg, CONTACTS)
    assert s.address == "jane@acme.example"
    assert s.authenticated is False
    assert s.contact is None


def test_reply_to_is_ignored():
    msg = {
        "from": "stranger@evil.example",
        "reply_to": ["jane@acme.example"],
        "authentication_results": passed("evil.example"),
    }
    s = identify(msg, CONTACTS)
    assert s.address == "stranger@evil.example"
    assert s.contact is None


def test_display_name_spoof_never_becomes_a_contact():
    msg = {"from": '"jane@acme.example" <evil@x.example>', "authentication_results": passed("x.example")}
    s = identify(msg, CONTACTS)
    assert s.address == "evil@x.example"
    assert s.contact is None


def test_missing_from_gives_no_address():
    s = identify({"authentication_results": passed("acme.example")}, CONTACTS)
    assert s.address is None and s.contact is None


def test_to_message_carries_sender_and_attachment_count():
    msg = {
        "from": "Jane <jane@acme.example>",
        "authentication_results": passed("acme.example"),
        "attachments": [{"attachment_id": "a"}, {"attachment_id": "b"}],
    }
    m, s = to_message("m7", msg, CONTACTS)
    assert (m.id, m.sender, m.sender_contact, m.attachments) == ("m7", "jane@acme.example", "c1", 2)
    assert m.label.readers == {"owner", contact("c1")}


def test_to_message_without_sender_has_no_reachable_address():
    m, s = to_message("m8", {"from": "a@x.example, b@y.example"}, CONTACTS)
    assert m.sender == "unknown@invalid"
    assert m.sender_contact is None
