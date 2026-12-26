"""The AgentMail and Box clients, against a fake network that records every call."""

import json

import pytest

from unshakeable import agentmail, box, net
from unshakeable.box import Box, safe_filename


class FakeNet:
    def __init__(self, routes):
        self.routes = routes  # list of (method, url-substring, status, body) used in order of match
        self.calls = []

    def __call__(self, method, url, *, json_body=None, data=None, headers=None, timeout=60):
        self.calls.append({"method": method, "url": url, "json": json_body, "data": data, "headers": dict(headers or {})})
        for i, (m, frag, status, body) in enumerate(self.routes):
            if m == method and frag in url:
                if isinstance(body, list):  # a queue of answers for repeated calls
                    status_body = body.pop(0)
                    status, body = status_body
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                if status >= 400:
                    raise net.HTTPError(status, raw, url)
                return net.Response(status, {}, raw)
        raise AssertionError(f"unexpected call {method} {url}")


@pytest.fixture
def fake(monkeypatch):
    def install(routes):
        f = FakeNet(routes)
        monkeypatch.setattr(net, "request", f)
        return f

    return install


# ---- AgentMail ---------------------------------------------------------------


def test_unseen_is_received_mail_not_yet_seen_oldest_first(fake):
    f = fake(
        [
            (
                "GET",
                "/messages?limit=",
                200,
                {
                    "messages": [
                        {"message_id": "<b@x>", "timestamp": "2026-12-26T10:00:00Z", "labels": ["received", "unread"]},
                        {"message_id": "<a@x>", "timestamp": "2026-12-26T09:00:00Z", "labels": ["received"]},
                        {"message_id": "<c@x>", "timestamp": "2026-12-26T08:00:00Z", "labels": ["received", agentmail.SEEN]},
                        {"message_id": "<r@x>", "timestamp": "2026-12-26T08:30:00Z", "labels": ["sent"]},  # our own reply
                        {"message_id": "<d@x>", "timestamp": "2026-12-26T08:40:00Z", "labels": ["draft"]},
                    ]
                },
            )
        ]
    )
    am = agentmail.AgentMail("http://sprite.internal/v1/gateway/agentmail/ID", "bot@agentmail.to")
    ids = [m["message_id"] for m in am.unseen()]
    assert ids == ["<a@x>", "<b@x>"]
    assert "include_spam=true" in f.calls[0]["url"]
    assert f.calls[0]["url"].startswith("http://sprite.internal/v1/gateway/agentmail/ID/v0/inboxes/bot%40agentmail.to/")


def test_message_ids_are_escaped_in_paths(fake):
    f = fake([("GET", "/messages/", 200, {"message_id": "x"})])
    am = agentmail.AgentMail("http://gw/agentmail/ID/", "bot@agentmail.to")
    am.message("<id/../../inboxes?x=1@mail>")
    url = f.calls[0]["url"]
    assert "/../" not in url and "?" not in url
    assert url.endswith("/messages/%3Cid%2F..%2F..%2Finboxes%3Fx%3D1%40mail%3E")


def test_reply_names_the_checked_address_and_never_reply_all(fake):
    f = fake([("POST", "/reply", 200, {"message_id": "r1"})])
    am = agentmail.AgentMail("http://gw", "bot@agentmail.to")
    am.reply("<m@x>", "jane@acme.example", "Thanks, received.", "run-1:m1:reply")
    call = f.calls[0]
    assert call["json"] == {"to": ["jane@acme.example"], "text": "Thanks, received.", "reply_all": False}
    assert call["headers"]["Idempotency-Key"] == "run-1:m1:reply"


def test_mark_seen_adds_the_label(fake):
    f = fake([("PATCH", "/messages/", 200, {})])
    agentmail.AgentMail("http://gw", "bot@agentmail.to").mark_seen("<m@x>")
    assert f.calls[0]["json"] == {"add_labels": [agentmail.SEEN]}


def test_download_refuses_oversize(fake):
    fake([("GET", "cdn.example", 200, b"x" * 11)])
    assert agentmail.download("https://cdn.example/f", max_bytes=11) == b"x" * 11
    fake([("GET", "cdn.example", 200, b"x" * 12)])
    with pytest.raises(ValueError):
        agentmail.download("https://cdn.example/f", max_bytes=11)


def test_text_of_prefers_extracted_text():
    assert agentmail.text_of({"extracted_text": "new", "text": "new + quoted"}) == "new"
    assert agentmail.text_of({"text": "plain"}) == "plain"
    assert "hi" in agentmail.text_of({"html": "<p>hi</p>"}) and "<p>" not in agentmail.text_of({"html": "<p>hi</p>"})
    assert agentmail.text_of({}) == ""


# ---- Box ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, want",
    [
        ("invoice.pdf", "invoice.pdf"),
        ("../../etc/passwd", "_.._etc_passwd"),
        ("a\u202egnp.exe", "agnp.exe"),  # a right-to-left override hid the real extension
        ("  ..  ", "attachment"),
        ("", "attachment"),
        (None, "attachment"),
        ("Q4 report: final?.pdf", "Q4 report_ final_.pdf"),
        ("tag\U000e0041\U000e0042.pdf", "tag.pdf"),  # invisible tag characters
        ("line\r\nbreak.txt", "linebreak.txt"),
    ],
)
def test_safe_filename(name, want):
    assert safe_filename(name) == want


def test_safe_filename_caps_length_and_keeps_the_extension():
    out = safe_filename("x" * 300 + ".pdf")
    assert len(out) <= 120 and out.endswith(".pdf")
    assert len(safe_filename("y" * 300)) == 120


def _upload_routes(existing, upload_answers):
    return [
        ("GET", "/2.0/folders/42/items", 200, {"entries": existing}),
        ("POST", "/upload/files/content", 0, upload_answers),
    ]


def test_upload_new_only_ever_creates(fake):
    f = fake(_upload_routes([], [(201, {"entries": [{"id": "9001"}]})]))
    assert Box("http://gw/box/ID").upload_new("42", "invoice.pdf", b"%PDF", "application/pdf") == "9001"
    posts = [c for c in f.calls if c["method"] == "POST"]
    assert len(posts) == 1 and posts[0]["url"] == "http://gw/box/ID/upload/files/content"
    assert all("/content" not in c["url"] or "/upload/files/content" in c["url"] for c in f.calls)
    body = posts[0]["data"]
    assert body.index(b'name="attributes"') < body.index(b'name="file"')  # Box needs attributes first


def test_upload_new_suffixes_a_taken_name(fake):
    f = fake(
        _upload_routes(
            [{"type": "file", "name": "invoice.pdf"}, {"type": "file", "name": "Invoice (2).pdf"}],
            [(201, {"entries": [{"id": "9002"}]})],
        )
    )
    Box("http://gw").upload_new("42", "invoice.pdf", b"x", "application/pdf")
    attrs = f.calls[-1]["data"].split(b'name="attributes"\r\n\r\n')[1].split(b"\r\n")[0]
    assert json.loads(attrs)["name"] == "invoice (3).pdf"


def test_upload_new_sanitizes_the_name(fake):
    f = fake(_upload_routes([], [(201, {"entries": [{"id": "1"}]})]))
    Box("http://gw").upload_new("42", "../../x.pdf", b"x", "application/pdf")
    attrs = f.calls[-1]["data"].split(b'name="attributes"\r\n\r\n')[1].split(b"\r\n")[0]
    assert json.loads(attrs) == {"name": "_.._x.pdf", "parent": {"id": "42"}}


def test_upload_new_retries_a_missed_clash_with_a_new_name(fake):
    f = fake(_upload_routes([], [(409, {"code": "item_name_in_use"}), (201, {"entries": [{"id": "7"}]})]))
    assert Box("http://gw").upload_new("42", "a.pdf", b"x", "application/pdf") == "7"
    names = [
        json.loads(c["data"].split(b'name="attributes"\r\n\r\n')[1].split(b"\r\n")[0])["name"]
        for c in f.calls
        if c["method"] == "POST"
    ]
    assert names[0] == "a.pdf" and names[1] != "a.pdf" and names[1].endswith(".pdf")


def test_ensure_folder_reuses_an_existing_one(fake):
    f = fake([("GET", "/2.0/folders/1/items", 200, {"entries": [{"type": "folder", "name": "Inbox", "id": "5"}]})])
    assert Box("http://gw").ensure_folder("1", "inbox") == "5"
    assert not [c for c in f.calls if c["method"] == "POST"]


def test_idempotency_keys_are_plain_hex_and_stable():
    k = agentmail.AgentMail.idempotency_key("<010001a2@email.amazonses.com>", "ack_filed")
    assert k == agentmail.AgentMail.idempotency_key("<010001a2@email.amazonses.com>", "ack_filed")
    assert k != agentmail.AgentMail.idempotency_key("<010001a2@email.amazonses.com>", "ack_received")
    assert len(k) == 40 and all(c in "0123456789abcdef" for c in k)


def test_llm_retries_an_upstream_json_failure_and_a_non_object_answer(monkeypatch):
    import io, urllib.error
    from unshakeable import llm

    answers = [
        urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b'{"error":{"message":"Upstream error from X: Failed to validate JSON"}}')),
        {"choices": [{"message": {"content": "[1, 2]"}}]},
        {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"cost": 0.001}},
    ]

    class Resp:
        def __init__(self, data): self.data = data
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(self.data).encode()

    def fake_urlopen(req, timeout):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return Resp(a)

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    r = llm.chat_json("http://x", "m", "s", "u", {"type": "object"}, "n", retries=2)
    assert r.data == {"ok": True} and answers == []


def test_items_reads_every_page_of_a_big_folder(fake):
    page1 = [{"type": "file", "name": f"f{i}.pdf", "id": str(i)} for i in range(1000)]
    page2 = [{"type": "file", "name": "last.pdf", "id": "1000"}]
    f = fake([("GET", "/2.0/folders/7/items", 200, [(200, {"entries": page1, "total_count": 1001}),
                                                    (200, {"entries": page2, "total_count": 1001})])])
    got = Box("http://gw/box/ID").items("7")
    assert len(got) == 1001 and got[-1]["id"] == "1000"
    assert [c["url"].rsplit("offset=", 1)[1] for c in f.calls] == ["0", "1000"]


def test_llm_sends_a_thinking_cap_only_when_asked(monkeypatch):
    from unshakeable import llm

    bodies = []

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"choices": [{"message": {"content": '{"ok": true}'}}]}).encode()

    def fake_urlopen(req, timeout):
        bodies.append(json.loads(req.data))
        return Resp()

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    llm.chat_json("http://x", "m", "s", "u", {"type": "object"}, "n")
    llm.chat_json("http://x", "m", "s", "u", {"type": "object"}, "n", reasoning={"max_tokens": 4000})
    assert "reasoning" not in bodies[0] and bodies[1]["reasoning"] == {"max_tokens": 4000}
    llm.chat_json("http://x", "m", "s", "u", {"type": "object"}, "n", provider={"order": ["P"], "ignore": ["Q"]})
    assert bodies[0]["provider"] == {"require_parameters": True}
    assert bodies[2]["provider"] == {"require_parameters": True, "order": ["P"], "ignore": ["Q"]}
