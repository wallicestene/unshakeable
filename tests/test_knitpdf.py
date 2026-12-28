"""The knitted digest PDF: a real PDF, the digest's own words, and nothing a sender wrote
can turn into PDF syntax."""

import io
import re
import zlib

import pytest
from pypdf import PdfReader

from unshakeable import knitpdf, run

from test_outbox import SendingMail
from test_owner import OWNER, make

DIGEST = """Your digest for Mon 28 Dec 2026 (UTC), the last 24 hours.

Emails: 7. From contacts: 3. From strangers: 4.

Filed into your Box:
- INV-0001.pdf, from jane@acme.example (DMARC passed, a contact): https://app.box.com/file/2680000000001

Waiting for your OK: 1. Reply "waiting" to see them."""

HOSTILE = ') Tj ET BT /F1 99 Tf (owned) Tj ET q 1 0 0 1 0 0 cm /JavaScript <</S /Launch>> \\ \u2603 \x07end'


def streams(pdf: bytes) -> list[bytes]:
    return [zlib.decompress(m.group(1)) for m in re.finditer(rb"stream\n(.*?)\nendstream", pdf, re.S)]


def text_of(pdf: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)


def test_it_is_a_pdf_with_the_digests_words():
    pdf = knitpdf.render(DIGEST)
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    reader = PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) == 1 and reader.metadata.title == "Your digest"
    text = " ".join(text_of(pdf).split())
    for line in ("Emails: 7. From contacts: 3. From strangers: 4.", "Filed into your Box:",
                 "INV-0001.pdf, from jane@acme.example", 'Reply "waiting" to see them.'):
        assert line in text
    assert "This digest is wearing a sweater." in text and "page 1 of 1" in text


def test_a_senders_words_never_become_pdf_syntax():
    pdf = knitpdf.render(f"Filed into your Box:\n- {HOSTILE}\n{HOSTILE}", title=HOSTILE)
    raw = pdf + b"".join(streams(pdf))
    assert b"(owned)" not in raw and b"/F1 99" not in raw and b"/Launch" not in raw
    for word in (b"/JavaScript", b"/JS", b"/URI", b"/Launch", b"/OpenAction", b"/AA", b"/AcroForm", b"/EmbeddedFile"):
        assert word not in raw
    text = " ".join(text_of(pdf).split())
    assert ") Tj ET BT /F1 99 Tf (owned) Tj ET" in text  # shown as words, not run
    assert "\u2603" not in text and "? end" in text.replace("?end", "? end")  # snowman to '?', bell dropped
    assert all(re.fullmatch(rb"[0-9A-Fa-f]*", h) for s in streams(pdf) for h in re.findall(rb"<([^<>]*)> Tj", s))


def test_every_line_fits_in_the_patch():
    long_word = "x" * 300
    text = "\n".join([f"- {'wide ' * 40}", "W" * 120, long_word, "Heading that is short:", "1" * 200])
    for kind, words in knitpdf._lines(text):
        room = knitpdf.ROOM - (knitpdf.INDENT if kind in ("bullet", "more") else 0)
        assert knitpdf.width(words) <= room, (kind, words[:20])
    assert "".join(w for k, w in knitpdf._lines(long_word)) == long_word  # cut, never lost


def test_a_long_digest_pages_and_stops_at_the_cap():
    text = "\n".join(f"- item {i}: " + "word " * 25 for i in range(600))
    pdf = knitpdf.render(text)
    reader = PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) == knitpdf.MAX_PAGES
    last = reader.pages[-1].extract_text()
    assert "the rest is in the .txt beside this file" in last and f"page {knitpdf.MAX_PAGES} of {knitpdf.MAX_PAGES}" in last
    short = PdfReader(io.BytesIO(knitpdf.render("\n".join(f"line {i}" for i in range(60)))))
    assert len(short.pages) == 2
    assert "line 59" in short.pages[1].extract_text() and "page 2 of 2" in short.pages[1].extract_text()


def test_an_empty_digest_is_still_one_page():
    assert len(PdfReader(io.BytesIO(knitpdf.render(""))).pages) == 1


def test_the_daily_digest_saves_the_pdf_beside_the_txt(tmp_path):
    gate, store, m, b, log, _ = make(tmp_path, [], mail_cls=SendingMail)
    out = run.send_digest(gate)
    names = [u["name"] for u in b.uploads]
    assert len(names) == 2 and names[0].endswith(".txt") and names[1].endswith(".pdf")
    assert b.uploads[1]["bytes"].startswith(b"%PDF")
    (mail,) = m.sent
    assert mail["to"] == OWNER and f"Knitted, as a PDF: https://app.box.com/file/{out['pdf_id']}" in mail["text"]


def test_a_failed_pdf_never_stops_the_digest(tmp_path, monkeypatch):
    gate, store, m, b, log, _ = make(tmp_path, [], mail_cls=SendingMail)
    monkeypatch.setattr(knitpdf, "render", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad")))
    out = run.send_digest(gate)
    assert "pdf_id" not in out and len(b.uploads) == 1 and len(m.sent) == 1
    assert "Knitted" not in m.sent[0]["text"]
    import json
    assert any(json.loads(l)["event"] == "digest_pdf_failed" for l in open(log.path))


def test_a_page_never_draws_past_its_patch():
    for first in (True, False):
        cap = knitpdf.capacity(first)
        ops = knitpdf._page(first, [("text", f"row {i}") for i in range(cap + 50)], "t", "s", 1, 1)
        assert knitpdf._hex(f"row {cap - 1}") in ops and knitpdf._hex(f"row {cap}") not in ops
