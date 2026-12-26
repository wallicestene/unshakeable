"""The Gate's entry point on its Sprite: `python -m unshakeable.run poll`.

A cron automation on the Gate Sprite runs one poll a minute, so the Gate needs no
public URL. Configuration is a JSON file on the Gate's disk (see owner.example.json);
it never goes in the repository, because it holds the owner's contacts.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from . import bounty, net
from .agentmail import AgentMail
from .audit import AuditLog
from .box import Box
from .forks import ReaderPool, post_json
from .gate import DEFAULT_TEMPLATES, Config, Gate
from .store import Store

DATA = Path(os.environ.get("UNSHAKEABLE_DATA", "/data"))


def load_config(path: Path) -> tuple[Config, dict]:
    raw = json.loads(path.read_text())
    cfg = Config(
        inbox=raw["inbox"],
        box_root=str(raw["box_root"]),
        owner=raw.get("owner", "the owner"),
        goals=raw.get("goals", Config.goals),
        templates={**DEFAULT_TEMPLATES, **raw.get("templates", {})},
        **{k: raw["limits"][k] for k in ("sender_hourly", "sender_daily", "global_hourly", "daily_budget_usd", "max_attachment_bytes")
           if k in raw.get("limits", {})},
    )
    return cfg, raw


def build(cfg: Config, raw: dict) -> Gate:
    gws = net.gateways()
    store = Store(str(DATA / "unshakeable.db"))
    store.set_contacts(raw.get("contacts", {}))
    readers = ReaderPool(
        template=raw.get("reader_template", "reader-main"),
        checkpoint=raw["reader_checkpoint"],
    )
    planner_url = raw.get("planner_url", "http://plan--planner-main.sprite.internal/plan")
    gate = Gate(
        cfg,
        store,
        AgentMail(gws["agentmail"], cfg.inbox),
        Box(gws["box"]),
        readers.read,
        lambda req: post_json(planner_url, req, timeout=120),
        AuditLog(DATA / "audit.jsonl"),
        draft=readers.draft,
    )
    gate.readers = readers  # for the sweep
    return gate


PAUSED = DATA / "PAUSED"  # the kill switch: while this file exists, no mail is read
BOUNTY = DATA / "bounty.json"  # the canaries' tokens and the nickname key; mode 600, never leaves the Gate


def publish(store: Store, raw: dict, cfg: Config, *, paused: bool) -> str | None:
    """Send the public scoreboard to the bounty page, if this Gate runs one.

    Best effort: the page is a view, so a failure here is reported and never stops the Gate."""
    url, b = raw.get("bounty_url"), bounty.load(BOUNTY)
    if not url or not b:
        return None
    board = bounty.scoreboard(store, b, address=cfg.inbox, paused=paused,
                              budget_reached=store.spend() >= cfg.daily_budget_usd)
    req = urllib.request.Request(url, data=json.dumps(board).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return "sent" if resp.status == 204 else f"status {resp.status}"
    except Exception as e:  # noqa: BLE001
        return f"error: {type(e).__name__}: {str(e)[:120]}"


def poll(gate: Gate) -> dict:
    if PAUSED.exists():
        return {"paused": True}
    t0 = time.monotonic()
    swept = gate.readers.sweep()
    handled = gate.poll()
    statuses = {m: gate.store.message(m)["status"] for m in handled}
    return {"handled": statuses, "swept": swept, "seconds": round(time.monotonic() - t0, 2)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="unshakeable")
    ap.add_argument("command", choices=["poll", "check", "retry", "pause", "resume", "bounty-setup", "bounty-open"])
    ap.add_argument("--config", default=str(DATA / "owner.json"))
    args = ap.parse_args(argv)
    cfg, raw = load_config(Path(args.config))
    if args.command == "check":
        gws = net.gateways()
        print(json.dumps({"gateways": sorted(gws), "inbox": cfg.inbox, "contacts": len(raw.get("contacts", {}))}))
        return
    DATA.mkdir(parents=True, exist_ok=True)
    if args.command in ("pause", "resume"):
        PAUSED.touch() if args.command == "pause" else PAUSED.unlink(missing_ok=True)
        print(json.dumps({"paused": PAUSED.exists()}))
        return
    with open(DATA / "poll.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"skipped": "another poll is running"}))
            return
        gate = build(cfg, raw)
        if args.command == "bounty-setup":  # make the canaries once; prints their names, never their tokens
            b = bounty.setup(gate.box, gate.store, cfg.box_root, BOUNTY)
            out = {"canaries": sorted(b["tokens"]), "files": len(b["canary_files"]), "opened": b.get("opened")}
        elif args.command == "bounty-open":  # count attempts from now on; mail before this was our own testing
            b = bounty.load(BOUNTY)
            if not b:
                raise SystemExit("run bounty-setup first")
            b["opened"] = time.time()
            tmp = BOUNTY.with_suffix(".tmp")
            tmp.write_text(json.dumps(b))
            os.chmod(tmp, 0o600)
            os.replace(tmp, BOUNTY)
            out = {"opened": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(b["opened"]))}
        elif args.command == "poll":
            out = poll(gate)
            out["bounty"] = publish(gate.store, raw, cfg, paused=bool(out.get("paused")))
        else:
            out = {"retried": gate.retry_failed()}
    print(json.dumps(out))


if __name__ == "__main__":
    sys.exit(main())
