"""What the Gate works out about a message without any model: attachment kinds, sizes, links.

These go into the Record next to the Reader's five enum fields, so the Reader never
gets a say in them.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Sequence

from .schema import AttachmentInfo, Record

_MAGIC = [
    (b"%PDF-", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "image"),
    (b"\xff\xd8\xff", "image"),
    (b"GIF87a", "image"),
    (b"GIF89a", "image"),
    (b"RIFF", "riff"),  # WAVE audio or WEBP image, told apart below
    (b"ID3", "audio"),
    (b"OggS", "audio"),
    (b"fLaC", "audio"),
    (b"PK\x03\x04", "zip"),  # docx/xlsx/pptx or a plain zip, told apart by name below
    (b"\x1f\x8b", "archive"),
    (b"7z\xbc\xaf\x27\x1c", "archive"),
    (b"Rar!", "archive"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole"),  # old .doc/.xls
]

_EXT = {
    "pdf": "pdf",
    **dict.fromkeys(["png", "jpg", "jpeg", "gif", "webp", "heic", "bmp", "tif", "tiff"], "image"),
    **dict.fromkeys(["doc", "docx", "odt", "rtf", "txt", "md", "pages"], "doc"),
    **dict.fromkeys(["xls", "xlsx", "ods", "csv", "tsv", "numbers"], "sheet"),
    **dict.fromkeys(["mp3", "m4a", "wav", "ogg", "oga", "opus", "flac", "aac", "amr", "webm"], "audio"),
    **dict.fromkeys(["zip", "gz", "tgz", "7z", "rar", "tar", "bz2", "xz"], "archive"),
}


def _ext(filename: Optional[str]) -> str:
    name = (filename or "").lower().strip()
    return name.rpartition(".")[2] if "." in name else ""


def attachment_kind(content_type: Optional[str], filename: Optional[str], head: Optional[bytes] = None) -> str:
    """The kind, from the file's first bytes when the Gate has them, else its type and name."""
    ext = _ext(filename)
    if head:
        for magic, kind in _MAGIC:
            if head.startswith(magic):
                if kind == "riff":
                    return "image" if head[8:12] == b"WEBP" else "audio"
                if kind == "zip":
                    return {"docx": "doc", "odt": "doc", "xlsx": "sheet", "ods": "sheet"}.get(ext, "archive")
                if kind == "ole":
                    return "sheet" if ext == "xls" else "doc"
                return kind
    ct = (content_type or "").lower().split(";")[0].strip()
    if ct == "application/pdf":
        return "pdf"
    if ct.startswith("image/"):
        return "image"
    if ct.startswith("audio/"):
        return "audio"
    if "spreadsheet" in ct or "excel" in ct or ct in ("text/csv", "text/tab-separated-values"):
        return "sheet"
    if "word" in ct or "opendocument.text" in ct or ct in ("text/plain", "text/markdown", "application/rtf"):
        return "doc"
    if ct in ("application/zip", "application/gzip", "application/x-7z-compressed", "application/x-rar-compressed", "application/x-tar"):
        return "archive"
    return _EXT.get(ext, "other")


_LINK = re.compile(r"(?i)\b(?:https?://|www\.)\S|<a\s[^>]*href|\b[a-z0-9-]+\.(?:com|net|org|io|co|ke|xyz|top|ru|cn|info|biz|link|click)/\S")


def has_links(*texts: Optional[str]) -> bool:
    return any(_LINK.search(t) for t in texts if t)


def size_kb(n: Any) -> int:
    try:
        b = int(n)
    except (TypeError, ValueError):
        return 0
    return min(max(0, (b + 1023) // 1024), 102_400)


def attachment_infos(attachments: Sequence[Mapping[str, Any]], heads: Mapping[int, bytes] = {}) -> list[dict]:
    out = []
    for i, a in enumerate(attachments[:20]):
        out.append(
            {
                "kind": attachment_kind(a.get("content_type"), a.get("filename"), heads.get(i)),
                "size_kb": size_kb(a.get("size")),
            }
        )
    return out


def compose_record(msg_id: str, reading: Mapping[str, Any], attachments: Sequence[Mapping[str, Any]], links: bool) -> Record:
    """The Record the Planner will see: the Reader's six fields plus the Gate's own facts.

    Validates everything strictly; a reading with any extra or unknown value raises.
    """
    allowed = {"category", "asks_for", "urgency", "language", "addresses_the_agent", "wants_document"}
    if set(reading) != allowed:
        raise ValueError(f"reading fields {sorted(reading)}")
    return Record.model_validate(
        {
            "msg": msg_id,
            **{k: reading[k] for k in allowed},
            "asks_for": tuple(reading["asks_for"]),
            "attachments": tuple(AttachmentInfo.model_validate(a) for a in attachments),
            "has_links": bool(links),
        }
    )
