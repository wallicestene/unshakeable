"""Box through the connector gateway (only the Gate Sprite may use it).

Measured on Dec 26: the connector forwards reading, creating folders and uploading,
including new versions of existing files. It refuses delete, share, collaborate,
move, rename, copy and metadata. This client exposes no way to upload a new
version: Unshakeable only ever adds new files.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from typing import Optional

from . import net


def safe_filename(name: Optional[str], fallback: str = "attachment") -> str:
    """A filename a stranger chose, made safe for Box: no slashes, controls or dot names, 120 chars at most."""
    name = unicodedata.normalize("NFKC", name or "")
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C")  # drop control and format chars
    name = re.sub(r"[\\/:*?\"<>|]+", "_", name).strip(" .")
    if not name or name in {".", ".."}:
        name = fallback
    if len(name) > 120:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 110] + dot + ext[:9]) if dot and len(ext) <= 9 else name[:120]
    return name


class Box:
    def __init__(self, gateway_base: str):
        self.base = gateway_base.rstrip("/")

    def items(self, folder_id: str, fields: str = "id,name,type") -> list[dict]:
        """Everything in a folder, every page of it."""
        out: list[dict] = []
        while True:
            page = net.get_json(f"{self.base}/2.0/folders/{folder_id}/items?fields={fields}&limit=1000&offset={len(out)}")
            entries = page.get("entries", [])
            out += entries
            if not entries or len(out) >= int(page.get("total_count", len(out))):
                return out

    def find(self, folder_id: str, name: str, kind: str) -> Optional[str]:
        for e in self.items(folder_id):
            if e.get("type") == kind and e.get("name", "").lower() == name.lower():
                return e["id"]
        return None

    def ensure_folder(self, parent_id: str, name: str) -> str:
        existing = self.find(parent_id, name, "folder")
        if existing:
            return existing
        try:
            return net.post_json(f"{self.base}/2.0/folders", {"name": name, "parent": {"id": parent_id}})["id"]
        except net.HTTPError as e:
            if e.status == 409:  # created meanwhile
                found = self.find(parent_id, name, "folder")
                if found:
                    return found
            raise

    def ensure_path(self, root_id: str, parts: list[str]) -> str:
        folder = root_id
        for part in parts:
            folder = self.ensure_folder(folder, part)
        return folder

    def download(self, file_id: str, max_bytes: int = 25 * 1024 * 1024) -> bytes:
        if not str(file_id).isdigit():
            raise ValueError("not a Box file id")
        data = net.request("GET", f"{self.base}/2.0/files/{file_id}/content", timeout=120).body
        if len(data) > max_bytes:
            raise ValueError(f"file is over {max_bytes} bytes")
        return data

    def upload_new(self, folder_id: str, name: str, content: bytes, content_type: str) -> str:
        return self.upload_named(folder_id, name, content, content_type)[0]

    def upload_named(self, folder_id: str, name: str, content: bytes, content_type: str) -> tuple[str, str]:
        """Upload a new file; return its id and the name it was stored under. A taken name
        gets a suffix; nothing is ever replaced.

        This posts only to /upload/files/content, which creates files. Box answers a
        name clash there with 409, never by adding a version.
        """
        name = safe_filename(name)
        taken = {e.get("name", "").lower() for e in self.items(folder_id)}
        stem, dot, ext = name.rpartition(".") if "." in name else (name, "", "")
        candidate, n = name, 1
        while candidate.lower() in taken:
            n += 1
            candidate = f"{stem} ({n}){dot}{ext}"
        for attempt in range(3):
            body, ctype = net.multipart(
                {"attributes": json.dumps({"name": candidate, "parent": {"id": folder_id}})},
                {"file": (candidate, content, content_type or "application/octet-stream")},
            )
            try:
                out = net.request(
                    "POST", f"{self.base}/upload/files/content", data=body, headers={"Content-Type": ctype}
                ).json()
                return out["entries"][0]["id"], candidate
            except net.HTTPError as e:
                if e.status != 409 or attempt == 2:
                    raise
                candidate = f"{stem} ({os.urandom(3).hex()}){dot}{ext}"  # the list missed a clash
        raise AssertionError("unreachable")
