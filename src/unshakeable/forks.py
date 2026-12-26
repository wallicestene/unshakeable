"""The Gate's throwaway Readers: fork one per message, call it, destroy it.

The Gate does this from inside its own Sprite through two lifecycle grants,
`sprite.fork` and `sprite.destroy`, from label `gate` to label `reader`. There is
no token: the platform checks the grant on every call (spike 7).
"""

from __future__ import annotations

import http.client
import json
import re
import socket
import subprocess
import time
import urllib.request
from typing import Any, Callable, Mapping, Optional

SOCK = "/.sprite/api.sock"
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


class ForkError(RuntimeError):
    pass


class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


def _check_name(name: str) -> str:
    if not _NAME.match(name):
        raise ForkError(f"bad Sprite name {name!r}")
    return name


class Lifecycle:
    """Fork and destroy through the guest bridge. Swappable in tests."""

    def __init__(self, sock: str = SOCK, timeout: float = 90):
        self.sock, self.timeout = sock, timeout

    def fork(self, source: str, checkpoint: str, name: str) -> None:
        body = json.dumps({"id": checkpoint, "new_sprite_name": _check_name(name)})
        conn = _UnixHTTP(self.sock, self.timeout)
        try:
            conn.request("POST", f"/v1/sprites/{_check_name(source)}/control/fork", body, {"Content-Type": "application/json"})
            resp = conn.getresponse()
            data = resp.read()
        finally:
            conn.close()
        if resp.status != 200:
            raise ForkError(f"fork {source}@{checkpoint} -> {resp.status}: {data[:200]!r}")

    def destroy(self, name: str) -> None:
        out = subprocess.run(["sprite-env", "sprite", "destroy", _check_name(name)], capture_output=True, text=True, timeout=60)
        if out.returncode != 0 and "not_found" not in (out.stderr + out.stdout):
            raise ForkError(f"destroy {name}: {(out.stderr or out.stdout)[:200]}")

    def granted_names(self, prefix: str) -> list[str]:
        """Sprites the Gate's grants reach whose names start with prefix (for the sweeper)."""
        out = subprocess.run(["sprite-env", "discover"], capture_output=True, text=True, timeout=60)
        names = set()
        try:
            for g in json.loads(out.stdout).get("service_grants", []):
                for d in g.get("destinations", []):
                    if str(d.get("name", "")).startswith(prefix):
                        names.add(d["name"])
        except (ValueError, AttributeError):
            pass
        return sorted(names)


def post_json(url: str, obj: Any, timeout: float = 90) -> dict:
    req = urllib.request.Request(url, data=json.dumps(obj).encode(), method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


class ReaderPool:
    """One fresh fork of the Reader template per message."""

    def __init__(
        self,
        template: str = "reader-main",
        checkpoint: str = "clean",
        service: str = "read",
        lifecycle: Optional[Lifecycle] = None,
        post: Callable[[str, Any], dict] = post_json,
        clock: Callable[[], float] = time.time,
    ):
        self.template, self.checkpoint, self.service = template, checkpoint, service
        self.life = lifecycle or Lifecycle()
        self.post, self.clock = post, clock
        self.prefix = template.split("-")[0] + "-m"  # forks are reader-m<msg>-<time>

    def fork_name(self, msg_id: str, job: str = "") -> str:
        return f"{self.prefix}{msg_id.lstrip('m')}{job}-{int(self.clock())}"

    def read(self, msg_id: str, item: Mapping[str, Any]) -> dict:
        """Fork, read, destroy. The fork is destroyed even when reading fails."""
        return self._once(msg_id, item, "read", "")

    def draft(self, msg_id: str, item: Mapping[str, Any]) -> dict:
        """Fork, draft a reply, destroy: a fresh fork, so the draft starts from the clean template too."""
        return self._once(msg_id, item, "draft", "d")

    def extract(self, box_id: str, data_b64: str) -> dict:
        """Fork, pull the words out of one Library file, destroy. The Gate never opens a file."""
        if not str(box_id).isdigit():
            raise ValueError("a Box file id is digits")
        return self._once(str(box_id), {"data": data_b64}, "extract", "x")

    def _once(self, msg_id: str, item: Mapping[str, Any], path: str, job: str) -> dict:
        name = self.fork_name(msg_id, job)
        timings: dict[str, float] = {}
        t0 = time.monotonic()
        self.life.fork(self.template, self.checkpoint, name)
        timings["fork_s"] = round(time.monotonic() - t0, 3)
        try:
            t1 = time.monotonic()
            out = self.post(f"http://{self.service}--{name}.sprite.internal/{path}", dict(item))
            timings[f"{path}_s"] = round(time.monotonic() - t1, 3)
        finally:
            t2 = time.monotonic()
            try:
                self.life.destroy(name)
            finally:
                timings["destroy_s"] = round(time.monotonic() - t2, 3)
        out = dict(out)
        out["fork"] = {"name": name, **timings}
        return out

    def sweep(self, max_age_s: int = 300) -> list[str]:
        """Destroy leftover forks older than max_age_s. Returns the names destroyed."""
        gone = []
        now = self.clock()
        for name in self.life.granted_names(self.prefix):
            m = re.match(rf"^{re.escape(self.prefix)}\d+[a-z]?-(\d+)$", name)  # read, d: draft, x: extract
            if m and now - int(m.group(1)) > max_age_s:
                try:
                    self.life.destroy(name)
                    gone.append(name)
                except ForkError:
                    pass
        return gone
