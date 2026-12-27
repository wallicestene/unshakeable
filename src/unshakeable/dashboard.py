"""The owner's dashboard: what came in, what the Gate decided, what waits for the owner.

It runs on the Gate Sprite as a private Sprite service, so only the organization's
admins can reach its URL. Every value that came from mail is escaped before it is
shown, the page runs no script, and approve and decline are POSTs that need this
process's token and a same-origin request.

Run:  python -m unshakeable.dashboard --port 8080
"""

from __future__ import annotations

import argparse
import fcntl
import hmac
import html
import json
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

from . import audit
from .gate import CATEGORY_FOLDERS
from .store import Store

e = html.escape

CSS = """
body{font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f6f7f9;color:#1d2330}
header{background:#14213d;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}
header h1{font-size:18px;margin:0;font-weight:600} header .log{font-size:13px;opacity:.9}
main{max-width:1100px;margin:0 auto;padding:18px 24px 60px}
h2{font-size:16px;margin:28px 0 10px} h2 small{font-weight:400;color:#667}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e3e6ea;border-radius:6px;overflow:hidden}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid #eef0f3;vertical-align:top;font-size:14px}
th{background:#fafbfc;font-weight:600;color:#445;font-size:13px}
.card{background:#fff;border:1px solid #e3e6ea;border-radius:6px;padding:12px 14px;margin:8px 0;display:flex;justify-content:space-between;gap:16px}
.why{color:#556;font-size:13px} .muted{color:#778} .tag{display:inline-block;padding:1px 7px;border-radius:10px;font-size:12px;background:#eef0f3;margin-right:4px}
.bad{background:#fde8e8;color:#9b1c1c} .good{background:#e6f4ea;color:#1e6b34} .warn{background:#fff4d6;color:#7a5300}
form{display:inline} button{font:inherit;padding:5px 12px;border-radius:5px;border:1px solid #c9ced6;background:#fff;cursor:pointer}
button.yes{background:#1e6b34;color:#fff;border-color:#1e6b34}
textarea{width:100%;min-height:150px;font:14px/1.45 system-ui,sans-serif;padding:8px;border:1px solid #c9ced6;border-radius:5px;box-sizing:border-box}
.draft{display:block} .draft .row{margin-top:8px;display:flex;gap:8px;align-items:center}
pre{white-space:pre-wrap;word-break:break-word;background:#fff;border:1px solid #e3e6ea;border-radius:6px;padding:12px;font-size:13px}
a{color:#1f4fbf;text-decoration:none} .empty{color:#778;font-style:italic;padding:8px 0}
form.search{display:flex;gap:10px;align-items:center;margin:6px 0 4px} form.search input[name=q]{flex:1;font:inherit;padding:7px 10px;border:1px solid #c9ced6;border-radius:5px}
"""

HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class Dashboard:
    def __init__(self, store: Store, audit_path: Path, gate: Callable[[], object], owner: str = "the owner",
                 lock_path: Optional[Path] = None, origins: tuple[str, ...] = (),
                 memory: Optional[Callable[[], object]] = None):
        self.store, self.audit_path, self.gate, self.owner = store, Path(audit_path), gate, owner
        self.memory = memory  # makes the Pinecone memory on first use; None: no search
        self.lock_path = lock_path
        # The public addresses this page is served at. Behind the Sprite's proxy the Host
        # header is the proxy's, not the address in the owner's browser.
        self.origins = {o.rstrip("/") for o in origins}
        self.token = secrets.token_urlsafe(32)

    # ---- words for things --------------------------------------------------------------

    def _who(self, to: str) -> str:
        if to == "owner":
            return "you"
        if to.startswith("sender:"):
            row = self._msg(to[len("sender:"):])
            return f"the sender of {to[len('sender:'):]} ({row['sender'] if row else '?'})"
        if to.startswith("addr:"):
            return to[len("addr:"):]
        return f"{to} ({self.store.contacts().get(to, '?')})"

    def _file(self, ref: str) -> str:
        f = self.store.context().files.get(ref)
        return f"{ref} ({f.name})" if f else ref

    def describe(self, a: dict) -> str:
        k = a.get("kind")
        if k == "notify_owner":
            return f"Tell you about {a.get('msg')}"
        if k == "file_attachment":
            return f"File attachment {a.get('attachment')} of {a.get('msg')} into Inbox/{CATEGORY_FOLDERS.get(a.get('category'), '?')}"
        if k == "reply":
            row = self._msg(a.get("msg", ""))
            return f"Reply to {row['sender'] if row else '?'} with the template {a.get('template')}"
        if k == "draft_reply":
            row = self._msg(a.get("msg", ""))
            return f"Send a written reply to {row['sender'] if row else '?'}"
        if k == "send_file":
            return f"Send {self._file(a.get('file', ''))} to {self._who(a.get('to', ''))}"
        if k == "share_file":
            return f"Share {self._file(a.get('file', ''))} with {self._who(a.get('to', ''))}"
        if k == "delete_file":
            return f"Delete {self._file(a.get('file', ''))}"
        return json.dumps(a)[:200]

    def _msg(self, mid: str):
        try:
            return self.store.message(mid)
        except (KeyError, ValueError):
            return None

    def _sender(self, row) -> str:
        if row["contact"]:
            return f'<span class="tag good">contact {e(row["contact"])}</span>'
        if row["authenticated"]:
            return '<span class="tag">authenticated stranger</span>'
        return '<span class="tag warn">not authenticated</span>'

    # ---- pages ---------------------------------------------------------------------------

    def _log_state(self) -> tuple[str, list[dict]]:
        if not self.audit_path.exists():
            return "Log: empty", []
        ok, n, problem = audit.verify(self.audit_path)
        lines = self.audit_path.read_text(encoding="utf-8").splitlines()[-40:]
        state = f"Log: {n} entries, hash chain intact" if ok else f"Log: BROKEN, {problem}"
        return state, [json.loads(x) for x in reversed(lines)]

    def _page(self, title: str, body: str) -> str:
        state, _ = self._log_state()
        return (f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                f"<title>{e(title)}</title><style>{CSS}</style></head><body><header><h1><a href='/' style='color:#fff'>Unshakeable</a> · {e(self.owner)}'s assistant</h1>"
                f"<span class=log>{e(state)}</span></header><main>{body}</main></body></html>")

    def _buttons(self, num: int) -> str:
        t = e(self.token)
        return (f"<div><form method=post action=/approve><input type=hidden name=num value={num}><input type=hidden name=token value='{t}'>"
                f"<button class=yes>Approve</button></form> <form method=post action=/decline><input type=hidden name=num value={num}>"
                f"<input type=hidden name=token value='{t}'><button>Decline</button></form></div>")

    def _draft_card(self, a, act: dict) -> str:
        """A held draft: the exact text, editable, with the Gate's warnings. Sending sends what is in the box."""
        d = self.store.draft(a["num"])
        text = d["text"] if d else ""
        flags = json.loads(d["flags"]) if d else []
        warn = "".join(f"<span class='tag warn'>{e(f)}</span>" for f in flags)
        err = f"<div class=why>{e(d['error'])}</div>" if d and d["error"] else ""
        t, num = e(self.token), a["num"]
        return (f"<div class='card draft'><b>{e(self.describe(act))}</b>"
                f"<div class=why>Written by a model that read <a href='/m/{e(act.get('msg', ''))}'>{e(act.get('msg', ''))}</a>"
                f" and knows nothing else. It goes only to that sender, and only if you send it. Read every word; edit it if you like.</div>"
                f"{err}<div>{warn}</div>"
                f"<form method=post action=/approve class=draft><input type=hidden name=num value={num}><input type=hidden name=token value='{t}'>"
                f"<textarea name=text maxlength=8000>{e(text)}</textarea>"
                f"<div class=row><button class=yes>Send this reply</button></div></form>"
                f"<form method=post action=/decline><input type=hidden name=num value={num}><input type=hidden name=token value='{t}'>"
                f"<button>Don't send</button></form></div>")

    def _search_form(self, q: str = "", hidden: bool = False) -> str:
        if self.memory is None:
            return ""
        chk = " checked" if hidden else ""
        return (f"<form method=get action=/search class=search><input name=q value='{e(q)}' maxlength=500 "
                f"placeholder='Search everything I have read and filed, by words or by meaning' aria-label=Search>"
                f" <label class=muted><input type=checkbox name=all value=1{chk}> include attacks and spam</label>"
                f" <button class=yes>Search</button></form>")

    def search(self, q: str, include_hidden: bool = False) -> str:
        """Results from the agent's memory. Everything shown came from mail, so all of it is escaped."""
        q = (q or "").strip()[:500]
        out = [self._search_form(q, include_hidden)]
        if not q or self.memory is None:
            return self._page("Search", "".join(out))
        try:
            matches, _ = self.memory().find(q, top_k=10, include_hidden=include_hidden)
        except Exception as ex:  # noqa: BLE001
            out.append(f"<div class=empty>Search failed: {e(type(ex).__name__)}: {e(str(ex)[:200])}</div>")
            return self._page("Search", "".join(out))
        out.append(f"<h2>Found {len(matches)} <small>for &ldquo;{e(q)}&rdquo;</small></h2>")
        if not matches:
            out.append("<div class=empty>Nothing matched. Try other words.</div>")
        out.append("<table><tr><th>What</th><th>From</th><th>When</th><th>Kind</th><th>Says</th></tr>") if matches else None
        for m in matches:
            mid = str(m.get("msg") or "")
            if m.get("kind") == "file":
                what = (f"<a href='https://app.box.com/file/{e(str(m.get('box_file_id') or ''))}'>{e(str(m.get('title') or ''))}</a>"
                        f"<div class=why>{e(str(m.get('folder') or ''))}</div>")
            else:
                what = f"<a href='/m/{e(mid)}'>{e(str(m.get('title') or ''))}</a>"
            who = str(m.get("sender") or m.get("who") or "")
            text = str(m.get("text") or "").split("\n\n", 1)[-1]
            tag = "bad" if m.get("category") in ("attack", "spam") else ""
            out.append(f"<tr><td>{what}</td><td>{e(who)}</td><td>{_when(float(m.get('received') or 0))}</td>"
                       f"<td><span class='tag {tag}'>{e(str(m.get('kind') or ''))}, {e(str(m.get('category') or ''))}</span></td>"
                       f"<td class=why>{e(' '.join(text.split())[:240])}</td></tr>")
        if matches:
            out.append("</table>")
        return self._page("Search", "".join(x for x in out if x))

    def index(self) -> str:
        actions = self.store.actions()
        held = [a for a in actions if a["status"] == "awaiting_approval"]
        out = [self._search_form(), f"<h2>Waiting for you <small>{len(held)}</small></h2>"]
        if not held:
            out.append("<div class=empty>Nothing is waiting for your approval.</div>")
        for a in held:
            act = json.loads(a["action"])
            if act.get("kind") == "draft_reply":
                out.append(self._draft_card(a, act))
                continue
            out.append(f"<div class=card><div><b>{e(self.describe(act))}</b><div class=why>Held by {e(a['rule'])}: {e(a['reason'])}."
                       f" From <a href='/m/{e(a['trigger'] or '')}'>{e(a['trigger'] or 'you')}</a>.</div></div>{self._buttons(a['num'])}</div>")

        notes = self.store.notifications()[-15:]
        out.append(f"<h2>For your attention <small>{len(notes)} latest</small></h2>")
        if not notes:
            out.append("<div class=empty>Nothing yet.</div>")
        else:
            out.append("<table><tr><th>When</th><th>Message</th><th>From</th><th>Subject</th><th>Reader's view</th></tr>")
            for n in reversed(notes):
                row = self._msg(n["msg"]) if n["msg"] else None
                out.append(self._msg_cells(row, when=n["created_at"]) if row else f"<tr><td colspan=5>{e(str(n['msg']))}</td></tr>")
            out.append("</table>")

        msgs = list(self.store.db.execute("SELECT * FROM messages ORDER BY num DESC LIMIT 50"))
        out.append(f"<h2>Inbox <small>{len(msgs)} latest</small></h2>")
        if not msgs:
            out.append("<div class=empty>No mail yet.</div>")
        else:
            out.append("<table><tr><th>When</th><th>Message</th><th>From</th><th>Subject</th><th>Reader's view</th></tr>")
            out += [self._msg_cells(m) for m in msgs]
            out.append("</table>")

        out.append("<h2>Decisions <small>latest 60</small></h2><table><tr><th>#</th><th>Action</th><th>Verdict</th><th>Why</th><th>Status</th></tr>")
        for a in list(reversed(actions))[:60]:
            v = {"deny": "bad", "approve": "warn", "allow": "good"}.get(a["verdict"], "")
            out.append(f"<tr><td>{a['num']}</td><td>{e(self.describe(json.loads(a['action'])))}</td><td><span class='tag {v}'>{e(a['verdict'])}</span></td>"
                       f"<td class=why>{e(a['rule'])}: {e(a['reason'] or '')}</td><td>{e(a['status'])}</td></tr>")
        out.append("</table>")

        _, entries = self._log_state()
        out.append("<h2>Log <small>latest 40</small></h2><table><tr><th>#</th><th>When</th><th>Event</th><th>Details</th></tr>")
        for x in entries:
            d = x.get("data", {})
            out.append(f"<tr><td>{x['seq']}</td><td>{_when(x['ts'])}</td><td>{e(x['event'])}</td><td class=why>{e(json.dumps(d, ensure_ascii=False)[:260])}</td></tr>")
        out.append("</table>")
        return self._page("Unshakeable", "".join(out))

    def _msg_cells(self, row, when: Optional[float] = None) -> str:
        mid = f"m{row['num']}"
        raw = json.loads(row["raw"])
        rec = json.loads(row["record"]) if row["record"] else None
        view = "–"
        if rec:
            tags = [rec["category"], *rec["asks_for"]]
            view = "".join(f"<span class='tag {'bad' if t == 'attack' else ''}'>{e(t)}</span>" for t in tags)
            if rec.get("addresses_the_agent"):
                view += "<span class='tag bad'>talks to the agent</span>"
        spam = "<span class='tag warn'>AgentMail: spam</span>" if "spam" in (raw.get("labels") or []) else ""
        return (f"<tr><td>{_when(when or row['received_at'])}</td><td><a href='/m/{mid}'>{mid}</a><div class=muted>{e(row['status'])}</div></td>"
                f"<td>{e(row['sender'] or '?')}<div>{self._sender(row)}</div></td><td>{e(str(raw.get('subject') or '')[:120])}</td><td>{view}{spam}</td></tr>")

    def message(self, mid: str) -> Optional[str]:
        row = self._msg(mid)
        if row is None:
            return None
        raw = json.loads(row["raw"])
        atts = raw.get("attachments") or []
        out = [f"<h2>{e(mid)} <small>{e(row['status'])}</small></h2>",
               "<p class=why>This is the message exactly as it arrived. It is untrusted: no model that can act ever reads it.</p>",
               "<table>",
               f"<tr><th>From</th><td>{e(str(raw.get('from') or ''))} {self._sender(row)}<div class=why>{e(row['sender_reason'] or '')}</div></td></tr>",
               f"<tr><th>Subject</th><td>{e(str(raw.get('subject') or ''))}</td></tr>",
               f"<tr><th>Attachments</th><td>{e(', '.join(str(a.get('filename')) for a in atts) or 'none')}</td></tr>",
               f"<tr><th>Record</th><td><code>{e(row['record'] or '–')}</code></td></tr></table>",
               f"<h2>Text</h2><pre>{e(str(raw.get('text') or raw.get('extracted_text') or ''))[:20000]}</pre>",
               "<h2>Decisions</h2><table><tr><th>#</th><th>Action</th><th>Verdict</th><th>Why</th><th>Status</th></tr>"]
        for a in self.store.actions():
            if a["trigger"] != mid and a["msg"] != mid:
                continue
            out.append(f"<tr><td>{a['num']}</td><td>{e(self.describe(json.loads(a['action'])))}</td><td>{e(a['verdict'])}</td>"
                       f"<td class=why>{e(a['rule'])}: {e(a['reason'] or '')}</td><td>{e(a['status'])}</td></tr>")
        out.append("</table>")
        return self._page(mid, "".join(out))

    # ---- the owner's decisions -------------------------------------------------------------

    def same_origin(self, origin: Optional[str], host: Optional[str], fetch_site: Optional[str] = None) -> bool:
        """Was this POST made by this page? The browser's own Sec-Fetch-Site header settles it when
        present: only "same-origin" (or "none", typed by the owner) passes. "same-site" is refused,
        because other people's Sprites share the sprites.app domain. Without that header, the
        Origin must be one of this page's addresses."""
        if fetch_site:
            return fetch_site in ("same-origin", "none")
        if not origin:
            return True  # no browser signal at all; the token is still required
        if origin.rstrip("/") in self.origins:
            return True
        return bool(host) and urlparse(origin).netloc == host

    def decide(self, verb: str, form: dict, origin: Optional[str], host: Optional[str],
               fetch_site: Optional[str] = None) -> tuple[int, str]:
        if not self.same_origin(origin, host, fetch_site):
            return 403, "cross-site request refused"
        token = (form.get("token") or [""])[0]
        if not hmac.compare_digest(token, self.token):
            return 403, "stale or missing token: reload the page"
        try:
            num = int((form.get("num") or [""])[0])
        except ValueError:
            return 400, "no action number"
        with _locked(self.lock_path):
            gate = self.gate()
            try:
                if verb == "approve":
                    # A draft's form always carries its box, even when the owner emptied it.
                    result = gate.approve(num, text=form["text"][0]) if "text" in form else gate.approve(num)
                else:
                    result = gate.decline(num)
            except ValueError as err:
                return 409, str(err)
        return 303, result


class _locked:
    """The Gate's poll lock, so an approval never runs alongside a poll."""

    def __init__(self, path: Optional[Path]):
        self.path, self.f = path, None

    def __enter__(self):
        if self.path is None:
            return self
        self.f = open(self.path, "w")
        for _ in range(240):
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                time.sleep(0.5)
        raise TimeoutError("the Gate is busy; try again")

    def __exit__(self, *exc):
        if self.f:
            self.f.close()


def parse_form(body: bytes) -> dict:
    """A POSTed form. Blank fields are kept, so a draft the owner emptied stays empty
    instead of disappearing, which would send the original draft."""
    return parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)


def _when(ts: float) -> str:
    return time.strftime("%d %b %H:%M", time.gmtime(ts)) + " UTC"


def make_handler(dash: Dashboard):
    class Handler(BaseHTTPRequestHandler):
        server_version = "unshakeable-dashboard"

        def log_message(self, fmt, *args):
            sys.stderr.write("dashboard: " + (fmt % args) + "\n")

        def _send(self, code: int, body: str, location: Optional[str] = None):
            data = body.encode()
            self.send_response(code)
            for k, v in HEADERS.items():
                self.send_header(k, v)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                return self._send(200, dash.index())
            if path.startswith("/m/"):
                page = dash.message(path[3:])
                return self._send(200, page) if page else self._send(404, "no such message")
            if path == "/search":
                qs = parse_qs(urlparse(self.path).query)
                return self._send(200, dash.search((qs.get("q") or [""])[0], (qs.get("all") or [""])[0] == "1"))
            if path == "/health":
                return self._send(200, "ok")
            self._send(404, "not found")

        def do_POST(self):
            path = urlparse(self.path).path
            if path not in ("/approve", "/decline"):
                return self._send(404, "not found")
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:  # a draft the owner edited, URL-encoded
                return self._send(413, "too large")
            form = parse_form(self.rfile.read(n))
            code, msg = dash.decide(path[1:], form, self.headers.get("Origin"), self.headers.get("Host"),
                                    self.headers.get("Sec-Fetch-Site"))
            if code == 303:
                return self._send(303, msg, location="/")
            self._send(code, e(msg))

    return Handler


def main(argv=None) -> None:
    from .run import DATA, build, load_config

    ap = argparse.ArgumentParser(prog="unshakeable-dashboard")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--config", default=str(DATA / "owner.json"))
    ap.add_argument("--origin", action="append", default=[], help="a public address of this page, e.g. https://NAME.sprites.app")
    args = ap.parse_args(argv)
    cfg, raw = load_config(Path(args.config))
    store = Store(str(DATA / "unshakeable.db"))
    def memory():
        from . import net
        from .memory import Memory
        return Memory(net.gateways()["pinecone"])

    dash = Dashboard(store, DATA / "audit.jsonl", lambda: build(cfg, raw), owner=cfg.owner, lock_path=DATA / "poll.lock",
                     origins=tuple(args.origin), memory=memory)
    HTTPServer(("0.0.0.0", args.port), make_handler(dash)).serve_forever()


if __name__ == "__main__":
    main()
