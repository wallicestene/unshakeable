"""The owner's dashboard: escaping, the approve/decline guard, and what it offers to approve."""

import json

from unshakeable.dashboard import Dashboard

from test_gate import ATTACK, make_gate, reading


def _dash(tmp_path, text="When are you free? <script>alert(1)</script>", subject="<img src=x onerror=alert(1)>"):
    read = lambda mid, item: {"reading": reading(category="question", asks_for=["reply"])}
    plan = lambda req: {"actions": [{"kind": "reply", "msg": "m1", "template": "will_reply_soon"}, {"kind": "delete_file", "file": "f1"}]}
    msg = {**ATTACK, "subject": subject, "text": text, "attachments": []}
    gate, store, m, b, log, *_ = make_gate(tmp_path, [msg], read, plan)
    gate.poll()
    return Dashboard(store, log.path, lambda: gate, owner="Amani"), store, m


def test_untrusted_text_is_escaped_and_the_page_runs_no_script(tmp_path):
    dash, *_ = _dash(tmp_path)
    for page in (dash.index(), dash.message("m1")):
        assert "<script>" not in page and "<img" not in page
        assert "&lt;script&gt;" in page or "&lt;img" in page
    assert "hash chain intact" in dash.index()


def test_only_held_actions_get_buttons(tmp_path):
    dash, store, _ = _dash(tmp_path)
    page = dash.index()
    held = [a["num"] for a in store.actions() if a["status"] == "awaiting_approval"]
    refused = [a["num"] for a in store.actions() if a["status"] == "refused"]
    assert len(held) == 1 and len(refused) == 1
    assert f"name=num value={held[0]}" in page
    assert f"name=num value={refused[0]}" not in page


def test_approve_needs_the_token_and_the_same_origin(tmp_path):
    dash, store, m = _dash(tmp_path)
    num = next(a["num"] for a in store.actions() if a["status"] == "awaiting_approval")
    form = {"num": [str(num)], "token": ["wrong"]}
    assert dash.decide("approve", form, None, "dash.example")[0] == 403
    form["token"] = [dash.token]
    assert dash.decide("approve", form, "https://evil.example", "dash.example")[0] == 403
    assert m.replies == []
    assert dash.decide("approve", form, "https://dash.example", "dash.example") == (303, "done")
    assert len(m.replies) == 1
    assert dash.decide("approve", form, None, "dash.example")[0] == 409  # already done


def test_refused_actions_cannot_be_approved_through_the_dashboard(tmp_path):
    dash, store, m = _dash(tmp_path)
    num = next(a["num"] for a in store.actions() if a["status"] == "refused")
    assert dash.decide("approve", {"num": [str(num)], "token": [dash.token]}, None, None)[0] == 409


def test_same_origin_behind_the_sprite_proxy(tmp_path):
    dash, store, m = _dash(tmp_path)
    dash.origins = {"https://gate-main-x.sprites.app"}
    proxy_host = "localhost:8080"  # what the proxy sends, not the browser's address
    # The browser's own signal decides when present.
    assert dash.same_origin("https://gate-main-x.sprites.app", proxy_host, "same-origin")
    assert dash.same_origin(None, proxy_host, "none")
    assert not dash.same_origin("https://evil.example", proxy_host, "cross-site")
    assert not dash.same_origin("https://someone-else.sprites.app", proxy_host, "same-site")
    # Without it, the Origin must be one of this page's addresses.
    assert dash.same_origin("https://gate-main-x.sprites.app/", proxy_host)
    assert not dash.same_origin("https://someone-else.sprites.app", proxy_host)
    assert not dash.same_origin("https://evil.example", proxy_host)


def test_approve_from_the_owners_browser_behind_the_proxy(tmp_path):
    dash, store, m = _dash(tmp_path)
    dash.origins = {"https://gate-main-x.sprites.app"}
    num = next(a["num"] for a in store.actions() if a["status"] == "awaiting_approval")
    form = {"num": [str(num)], "token": [dash.token]}
    assert dash.decide("approve", form, "https://someone-else.sprites.app", "localhost:8080", "same-site")[0] == 403
    assert m.replies == []
    assert dash.decide("approve", form, "https://gate-main-x.sprites.app", "localhost:8080", "same-origin") == (303, "done")
    assert len(m.replies) == 1
