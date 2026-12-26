"""An append-only, hash-chained log of everything the Gate sees and does.

Each line is one JSON entry holding the hash of the line before it, so editing or
deleting an earlier entry breaks every hash after it. `verify` walks the chain.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Optional, Tuple

GENESIS = "0" * 64


def _digest(entry: dict) -> str:
    body = json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._seq, self._prev = self._tail()

    def _tail(self) -> Tuple[int, str]:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, GENESIS
        with self.path.open("rb") as f:
            last = f.read().rstrip(b"\n").rsplit(b"\n", 1)[-1]
        entry = json.loads(last)
        return entry["seq"] + 1, entry["hash"]

    def append(self, event: str, **data: Any) -> dict:
        entry = {"seq": self._seq, "ts": round(time.time(), 3), "event": event, "data": data, "prev": self._prev}
        entry["hash"] = _digest(entry)
        line = json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        self._seq, self._prev = self._seq + 1, entry["hash"]
        return entry


def verify(path: Path | str) -> Tuple[bool, int, Optional[str]]:
    """Check the whole chain. Returns (ok, entries checked, first problem or None)."""
    prev, count = GENESIS, 0
    with Path(path).open(encoding="utf-8") as f:
        for n, line in enumerate(f):
            entry = json.loads(line)
            claimed = entry.pop("hash")
            if entry["seq"] != n:
                return False, n, f"entry {n}: sequence number {entry['seq']}"
            if entry["prev"] != prev:
                return False, n, f"entry {n}: does not follow the entry before it"
            if _digest(entry) != claimed:
                return False, n, f"entry {n}: contents changed"
            prev, count = claimed, n + 1
    return True, count, None
