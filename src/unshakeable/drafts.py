"""Drafted replies: text a model wrote after reading one email, for the owner to read first.

A draft is the only way free text reaches outbound mail, and only on the owner's say:
- it is written in a throwaway Reader fork that holds no keys and no data, so it can't
  contain anything private the email didn't already contain;
- it goes only back to the sender of that email, and only if their mail authenticated;
- it is sent only after the owner reads it, and edits it if they like, on the dashboard.

This module cleans a draft and flags what the owner should look at twice. The flags are
plain code, never a model.
"""

from __future__ import annotations

import re
import unicodedata

MAX_CHARS = 2000  # a draft from the model; the owner's own edit may be longer
MAX_OWNER_CHARS = 8000
COPY_RUN = 8  # this many words in a row, copied from the incoming email, get flagged

_LINK = re.compile(r"https?://|www\.|\b[a-z0-9-]+\.(com|net|org|io|co|me|app|link|xyz|ru|cn|ke)\b/?", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_NUMBER = re.compile(r"\d(?:[\d\s().-]{4,}\d)")
_WORD = re.compile(r"\w+", re.UNICODE)


def clean(text: object, limit: int = MAX_CHARS) -> str:
    """Plain text only: drop control and invisible format characters, normalise newlines, cap the length."""
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = "".join(ch for ch in s if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s[:limit]


def _words(s: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(s)]


def copied_run(draft: str, source: str, n: int = COPY_RUN) -> bool:
    """Does the draft repeat n or more words in a row from the source?"""
    src = _words(source)
    grams = {tuple(src[i:i + n]) for i in range(len(src) - n + 1)}
    d = _words(draft)
    return any(tuple(d[i:i + n]) in grams for i in range(len(d) - n + 1))


def flags(draft: str, source: str) -> list[str]:
    """What the owner should check before sending."""
    out = []
    if _LINK.search(draft):
        out.append("has a link")
    if _EMAIL.search(draft):
        out.append("has an email address")
    if _NUMBER.search(draft):
        out.append("has a long number")
    if copied_run(draft, source):
        out.append(f"repeats {COPY_RUN} or more words from the incoming email")
    return out
