"""The words in a PDF or Word file, for searching the owner's Library.

This runs only inside a throwaway Reader fork: it holds no keys, can reach nothing but the
model gateway, and is destroyed after one file. The Gate never parses a file. Opening a
file someone else made is the risky part, so it happens where there is nothing to steal,
in a child process with limits on its memory and its time, and the words it returns are
only ever indexed for the owner's own search. No model reads them.

Run as `python -m unshakeable.extract < file`: it prints one JSON object.
"""

from __future__ import annotations

import html
import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Optional

MAX_BYTES = 10 * 1024 * 1024  # the biggest file accepted
MAX_PAGES = 60  # a PDF's first pages only
MAX_CHARS = 200_000  # words returned, at most
MAX_XML = 20 * 1024 * 1024  # a Word file's text part, unpacked: stops a zip bomb
TIMEOUT_S = 30
MEMORY_BYTES = 768 * 1024 * 1024
KINDS = ("pdf", "docx")


class ExtractError(Exception):
    pass


def kind_of(data: bytes) -> Optional[str]:
    """What the bytes are, from the bytes themselves, never from the name."""
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return "docx" if "word/document.xml" in z.namelist() else None
        except zipfile.BadZipFile:
            return None
    return None


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def clean(text: str) -> tuple[str, bool]:
    """Plain words: no control or direction-changing characters, no runs of blank lines."""
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return (text[:MAX_CHARS], True) if len(text) > MAX_CHARS else (text, False)


def pdf_text(data: bytes) -> tuple[str, int]:
    from pypdf import PdfReader  # only the Reader template has it installed

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise ExtractError("the PDF is encrypted")
    pages = reader.pages
    parts = []
    for i in range(min(len(pages), MAX_PAGES)):
        parts.append(pages[i].extract_text() or "")
        if sum(map(len, parts)) > MAX_CHARS:
            break
    return "\n\n".join(parts), len(pages)


_PARA = re.compile(r"</w:p>")
_RUN = re.compile(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>|<w:tab\s*/>|<w:br\s*/>")


def docx_text(data: bytes) -> str:
    """The body text of a .docx, read with a pattern, not an XML parser, so entity tricks have
    nothing to expand."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > MAX_XML:
            raise ExtractError("the Word file's text part is too big")
        with z.open(info) as f:
            xml = f.read(MAX_XML + 1).decode("utf-8", "replace")
    if len(xml) > MAX_XML:
        raise ExtractError("the Word file's text part is too big")
    out = []
    for para in _PARA.split(xml):
        words = []
        for m in _RUN.finditer(para):
            tag = m.group(0)
            words.append(m.group(1) if m.group(1) is not None else ("\t" if tag.startswith("<w:tab") else "\n"))
        out.append(html.unescape("".join(words)))
    return "\n".join(out)


def extract(data: bytes) -> dict[str, Any]:
    if len(data) > MAX_BYTES:
        raise ExtractError("the file is too big")
    kind = kind_of(data)
    if kind == "pdf":
        raw, pages = pdf_text(data)
    elif kind == "docx":
        raw, pages = docx_text(data), None
    else:
        raise ExtractError("not a PDF or Word file")
    text, truncated = clean(raw)
    return {"kind": kind, "text": text, "pages": pages, "truncated": truncated}


def _limits() -> None:  # pragma: no cover - runs in the child
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT_S, TIMEOUT_S))
    if sys.platform.startswith("linux"):  # the Reader runs on Linux; macOS can't cap address space
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))


def extract_limited(data: bytes) -> dict[str, Any]:
    """extract() in a child process with capped memory and time, so a hostile file can at
    worst kill the child."""
    if len(data) > MAX_BYTES:
        raise ExtractError("the file is too big")
    try:
        done = subprocess.run(
            [sys.executable, "-s", "-m", "unshakeable.extract"], input=data, capture_output=True,
            timeout=TIMEOUT_S + 5, cwd=str(Path(__file__).resolve().parent.parent), preexec_fn=_limits,
        )
    except subprocess.TimeoutExpired:
        raise ExtractError("reading the file took too long") from None
    try:
        out = json.loads(done.stdout)
    except ValueError:
        raise ExtractError(f"the reader stopped (exit {done.returncode})") from None
    if not isinstance(out, dict) or "error" in out:
        raise ExtractError(str(out.get("error") if isinstance(out, dict) else "bad answer")[:200])
    return out


def main() -> None:  # pragma: no cover - the child process
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    try:
        out = extract(data)
    except ExtractError as e:
        out = {"error": str(e)}
    except Exception as e:  # noqa: BLE001 - a hostile file can raise anything
        out = {"error": f"could not read the file ({type(e).__name__})"}
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
