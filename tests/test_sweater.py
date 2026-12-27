"""The knitted HTML emails: loud on the outside, nothing hostile can get through them.
Every word is escaped, the only links go to Box, and the plain text never changes."""

import re
from html.parser import HTMLParser

import pytest

from unshakeable import sweater

from test_owner import FakeMemory, from_owner, make

HOSTILE = [
    "<script>alert(1)</script>",
    '"><img src=x onerror=alert(1)>',
    "<a href=\"javascript:alert(1)\">click</a>",
    "<style>body{display:none}</style>",
    "https://evil.example/steal?x=1",
    "https://app.box.com.evil.example/file/1",
    'https://app.box.com/file/12"><script>x</script>',
    '<script>before()</script> filed here: https://app.box.com/file/34',
    "&lt;already escaped&gt; & ampersands",
    "<!-- comment --><iframe src=//evil.example>",
]
ALLOWED_TAGS = {"html", "head", "meta", "title", "body", "table", "tr", "td", "p", "a", "div", "br"}


class Tags(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags, self.attrs, self.text = [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs += [(tag, k, v) for k, v in attrs]

    def handle_data(self, data):
        self.text.append(data)

    def handle_comment(self, data):
        raise AssertionError(f"a comment got through: {data}")


def parsed(html):
    p = Tags()
    p.feed(html)
    return p


def test_hostile_text_stays_text():
    text = "Subject lines from mail:\n" + "\n".join(f"- {h}" for h in HOSTILE) + "\n\n" + "\n".join(HOSTILE)
    out = sweater.render(text, title=HOSTILE[0], signer=HOSTILE[1])
    p = parsed(out)
    assert set(p.tags) <= ALLOWED_TAGS, set(p.tags) - ALLOWED_TAGS
    assert not any(k.lower().startswith("on") for _, k, _ in p.attrs)
    hrefs = [v for t, k, v in p.attrs if k == "href"]
    assert hrefs and all(re.fullmatch(r"https://app\.box\.com/(file|folder)/\d+", h) for h in hrefs), hrefs
    visible = "".join(p.text)
    for h in HOSTILE[:4]:
        assert h in visible  # shown to the reader as the words they are, not run
    assert "<script" not in out.lower() and "<img" not in out.lower() and "<iframe" not in out.lower()


def test_only_box_links_become_links():
    out = sweater.render("a https://app.box.com/file/2680473563040 b https://app.box.com/folder/7 "
                         "c https://evil.example/x d https://app.box.com.evil.example/file/1", "t")
    hrefs = [v for t, k, v in parsed(out).attrs if k == "href"]
    assert hrefs == ["https://app.box.com/file/2680473563040", "https://app.box.com/folder/7"]


def test_a_long_digest_stays_under_gmails_clipping_size():
    text = "\n".join(f"- file-{i}.pdf, from someone{i}@example.com (a stranger, address not proven), read as invoice: "
                     f"https://app.box.com/file/{10**12 + i}" for i in range(80))
    assert len(sweater.render(text, "Your digest").encode()) < 100_000


@pytest.mark.parametrize("mode,owner_gets,others_get", [("owner", True, False), ("everyone", True, True),
                                                       ("off", False, False), ("bogus", True, False)])
def test_who_wears_the_sweater(mode, owner_gets, others_get):
    assert sweater.wanted(mode, to_owner=True) is owner_gets
    assert sweater.wanted(mode, to_owner=False) is others_get


def test_the_owner_gets_the_sweater_and_the_same_plain_text(tmp_path):
    gate, store, m, *_ = make(tmp_path, [from_owner("help")])
    gate.poll()
    (r,) = m.replies
    assert r["text"].startswith("Here is what I can do")
    assert "What I can do" in r["html"] and "knitted by Waweru&#x27;s assistant" in r["html"]


def test_a_contact_gets_plain_text_unless_the_owner_turns_the_sweater_on(tmp_path):
    from test_gate import INVOICE
    plan = lambda req: {"actions": [{"kind": "reply", "msg": "m1", "template": "ack_filed"}]}
    gate, store, m, *_ = make(tmp_path, [INVOICE], plan=plan)
    gate.poll()
    assert "html" not in m.replies[0]
    (tmp_path / "2").mkdir()
    gate2, store2, m2, *_ = make(tmp_path / "2", [INVOICE], plan=plan)
    gate2.cfg.sweater = "everyone"
    gate2.poll()
    assert m2.replies[0]["text"] == m.replies[0]["text"]  # the same words, knitted or not
    assert "Got it, thank you" in m2.replies[0]["html"]


def test_mail_borne_search_results_are_escaped_in_the_owners_sweater(tmp_path):
    evil = {"_id": "email:m9", "kind": "email", "title": '<img src=x onerror=alert(1)> Invoice',
            "text": "<script>steal()</script> the invoice is attached", "who": "stranger",
            "sender": '"><b>x</b>@evil.example', "received": 1798300000, "category": "invoice"}
    mem = FakeMemory([evil])
    gate, store, m, *_ = make(tmp_path, [from_owner("find invoice")], memory=mem)
    gate.poll()
    (r,) = m.replies
    low = r["html"].lower()
    assert "<img" not in low and "<script" not in low and "<b>" not in low
    assert "&lt;img src=x onerror=alert(1)&gt;" in r["html"]
