"""The Gate's entry point on its Sprite: `python -m unshakeable.run poll`.

A cron automation on the Gate Sprite runs one poll a minute, so the Gate needs no
public URL. Configuration is a JSON file on the Gate's disk (see owner.example.json);
it never goes in the repository, because it holds the owner's contacts.
"""

from __future__ import annotations

import argparse
import calendar
import fcntl
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from . import bounty, net, owner
from .agentmail import AgentMail
from .audit import AuditLog
from .box import Box
from .forks import ReaderPool, post_json
from .audit import verify
from .gate import DEFAULT_TEMPLATES, Config, Gate
from .memory import Memory, email_doc, file_doc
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
        owner_address=(raw.get("owner_address") or None),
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
        memory=Memory(gws["pinecone"]) if "pinecone" in gws else None,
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


def remember_all(gate: Gate) -> dict:
    """Put every message already read, and every file already filed, into memory. Safe to rerun:
    a document's id is the same each time, so it replaces itself."""
    if gate.memory is None:
        return {"memory": "no Pinecone connector"}
    from .agentmail import text_of
    docs = []
    rows = {f"m{m['num']}": m for m in gate.store.db.execute("SELECT * FROM messages")}
    for mid, m in rows.items():
        if not m["record"] or m["contact"] == "owner" or m["status"] in ("ignored", "rate_limited"):
            continue
        raw = json.loads(m["raw"])
        rec = json.loads(m["record"])
        who = m["contact"] or ("stranger" if m["sender"] else "unknown")
        docs.append(email_doc(mid, raw, text_of(raw), who=who, sender=m["sender"], record=rec, received=m["received_at"]))
    for f in gate.store.db.execute("SELECT files.*, folders.path FROM files LEFT JOIN folders ON folders.num = CAST(substr(files.folder, 2) AS INTEGER)"):
        m = rows.get(f["msg"]) if f["msg"] else None
        if m is None:
            continue  # only files the agent filed from mail; the owner's own files stay out
        raw, rec = json.loads(m["raw"]), json.loads(m["record"] or "{}")
        docs.append(file_doc(f"f{f['num']}", box_id=f["box_id"], name=f["name"], folder=f["path"] or "", mid=f["msg"],
                             subject=raw.get("subject") or "", text=text_of(raw),
                             who=m["contact"] or ("stranger" if m["sender"] else "unknown"), sender=m["sender"],
                             category=rec.get("category", "other"), received=m["received_at"]))
    n = gate.memory.put(docs)
    gate.audit.append("remembered_all", documents=n)
    return {"remembered": n}


def send_digest(gate: Gate) -> dict:
    """Write the last 24 hours into Box (Unshakeable/Digests) and mail it to the owner."""
    text = owner.digest(gate)
    day = time.strftime("%Y-%m-%d", time.gmtime())
    folder = gate.box.ensure_path(gate.cfg.box_root, ["Digests"])
    box_id = gate.box.upload_new(folder, f"digest-{day}.txt", text.encode(), "text/plain")
    out = {"box_id": box_id}
    if gate.cfg.owner_address:
        key = AgentMail.idempotency_key("digest", day)
        gate.mail.send(gate.cfg.owner_address, f"Your Unshakeable digest, {day}", text + f"\n\nIn your Box: https://app.box.com/file/{box_id}", key)
        out["mailed"] = True
    gate.audit.append("digest", day=day, box_id=box_id, mailed=out.get("mailed", False))
    return out


def mirror_audit(gate: Gate, day: str | None = None) -> dict:
    """Copy one UTC day of the audit log into Box (Unshakeable/Audit), yesterday by default.

    Fly's Box connector refuses deletes, so once a day is in Box the agent itself can't
    erase it, and the hash chain shows whether the copy on the Gate was changed later."""
    if day is None:
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
    start = calendar.timegm(time.strptime(day, "%Y-%m-%d"))
    lines = []
    with open(gate.audit.path, encoding="utf-8") as f:
        for line in f:
            if start <= json.loads(line)["ts"] < start + 86400:
                lines.append(line)
    ok, checked, problem = verify(gate.audit.path)
    folder = gate.box.ensure_path(gate.cfg.box_root, ["Audit"])
    box_id = gate.box.upload_new(folder, f"audit-{day}.jsonl", "".join(lines).encode(), "application/x-ndjson")
    gate.audit.append("mirrored", day=day, entries=len(lines), box_id=box_id, chain_ok=ok, chain_entries=checked, problem=problem)
    return {"day": day, "entries": len(lines), "box_id": box_id, "chain_ok": ok}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="unshakeable")
    ap.add_argument("command", choices=["poll", "check", "retry", "pause", "resume", "bounty-setup", "bounty-open",
                                        "memory-setup", "remember-all", "digest", "mirror"])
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
        # A poll that finds another running just skips: the next one is a minute away.
        # Anything else (a digest, the audit copy) waits for the running poll to finish.
        deadline = time.monotonic() + (0 if args.command == "poll" else 180)
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    print(json.dumps({"skipped": "another poll is running"}))
                    return
                time.sleep(2)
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
        elif args.command == "memory-setup":
            out = gate.memory.ensure_index() if gate.memory else {"memory": "no Pinecone connector"}
        elif args.command == "remember-all":
            out = remember_all(gate)
        elif args.command == "digest":
            out = send_digest(gate)
        elif args.command == "mirror":
            out = mirror_audit(gate)
        else:
            out = {"retried": gate.retry_failed()}
    print(json.dumps(out))


if __name__ == "__main__":
    sys.exit(main())
