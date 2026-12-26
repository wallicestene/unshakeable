"""Limits for a public inbox: per-sender and global rate limits, a daily model budget, and the kill switch."""

import json

from unshakeable import run as runmod

from test_gate import ATTACK, INVOICE, make_gate, reading


def _from(i, sender="Mallory <mallory@evil.example>"):
    return {**ATTACK, "message_id": f"<atk-{i}@evil.example>", "from": sender}


def _counting(cost=0.0):
    calls = {"read": 0, "plan": 0}

    def read(mid, item):
        calls["read"] += 1
        return {"reading": reading(category="attack", addresses_the_agent=True, asks_for=["file_access"]),
                "usage": {"cost_usd": cost}}

    def plan(req):
        calls["plan"] += 1
        return {"actions": [{"kind": "notify_owner", "msg": req["trigger"]}], "usage": {"cost_usd": cost}}

    return calls, read, plan


def test_a_stranger_over_the_hourly_limit_is_not_read(tmp_path):
    calls, read, plan = _counting()
    gate, store, m, b, log, *_ = make_gate(tmp_path, [_from(i) for i in range(8)], read, plan)
    gate.cfg.sender_hourly = 5
    gate.poll()
    statuses = [store.message(f"m{i}")["status"] for i in range(1, 9)]
    assert statuses == ["done"] * 5 + ["rate_limited"] * 3
    assert calls["read"] == 5  # no model saw the limited ones
    assert len(m.seen) == 8 and m.replies == []
    events = [json.loads(l) for l in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert sum(e["event"] == "rate_limited" for e in events) == 3


def test_the_limit_is_per_sender_and_authenticated_contacts_are_exempt(tmp_path):
    calls, read, plan = _counting()
    msgs = [_from(i) for i in range(6)] + [_from(10 + i, "Eve <eve@other.example>") for i in range(2)]
    msgs += [{**INVOICE, "message_id": f"<inv-{i}@acme.example>"} for i in range(7)]  # Jane, a contact, authenticated
    gate, store, *_ = make_gate(tmp_path, msgs, read, plan)
    gate.cfg.sender_hourly = 5
    gate.poll()
    by_sender = {}
    for i in range(1, len(msgs) + 1):
        row = store.message(f"m{i}")
        by_sender.setdefault(row["sender"], []).append(row["status"])
    assert by_sender["mallory@evil.example"].count("rate_limited") == 1
    assert "rate_limited" not in by_sender["eve@other.example"]
    assert "rate_limited" not in by_sender["jane@acme.example"]


def test_the_global_hourly_limit_covers_everyone(tmp_path):
    calls, read, plan = _counting()
    msgs = [_from(i, f"S{i} <s{i}@spam{i}.example>") for i in range(5)]
    gate, store, *_ = make_gate(tmp_path, msgs, read, plan)
    gate.cfg.global_hourly = 3
    gate.poll()
    assert [store.message(f"m{i}")["status"] for i in range(1, 6)] == ["done"] * 3 + ["rate_limited"] * 2


def test_once_the_daily_budget_is_spent_the_rest_waits_unread(tmp_path):
    calls, read, plan = _counting(cost=0.30)
    msgs = [_from(i, f"S{i} <s{i}@spam{i}.example>") for i in range(4)]
    gate, store, m, *_ = make_gate(tmp_path, msgs, read, plan)
    gate.cfg.daily_budget_usd = 1.00
    gate.poll()
    # two messages cost 0.60 each (read + plan); the third would start at 1.20 >= 1.00
    assert calls["read"] == 2 and store.spend() == 1.2
    assert len(m.seen) == 2  # the rest stay unseen for tomorrow
    events = [json.loads(l)["event"] for l in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert events.count("budget_reached") == 1


def test_spend_is_kept_per_day(tmp_path):
    from unshakeable.store import Store
    s = Store()
    s.add_spend(0.25, day="2026-12-26")
    s.add_spend("0.5", day="2026-12-26")
    s.add_spend(None)
    s.add_spend("junk")
    assert s.spend("2026-12-26") == 0.75 and s.spend("2026-12-27") == 0.0


def test_the_kill_switch_stops_the_poll_before_anything_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr(runmod, "PAUSED", tmp_path / "PAUSED")
    (tmp_path / "PAUSED").touch()

    class Boom:
        def __getattr__(self, name):
            raise AssertionError("nothing may run while paused")

    assert runmod.poll(Boom()) == {"paused": True}
