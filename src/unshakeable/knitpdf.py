"""The daily digest as a knitted PDF, saved in the owner's Box next to the plain .txt.

The same sweater as the agent's emails (sweater.py): zigzags, gold studs, snowflakes and
little trees knitted across the top, a white patch with green stitching for the words, a
dark red hem with a gold pom-pom. Opened in Box, the digest is wearing it.

Written by hand, with no PDF library, and built so that the words can't become PDF:
  - every piece of text goes into the file as hex (<48656c6c6f>), so no character a
    sender chose (a bracket, a backslash, a line break) can end a string or start an
    operator;
  - text is mapped to the PDF's own Latin character set; anything outside it becomes "?";
  - no links, no scripts, no forms, no embedded files, no fonts: the PDF's built-in
    Helvetica and ZapfDingbats only;
  - at most MAX_PAGES pages; anything longer says the rest is in the .txt beside it.
"""

from __future__ import annotations

import unicodedata
import zlib

from . import sweater

W, H = 595.0, 842.0  # A4, in points
REPEAT = 2  # the 56-stitch knit, twice across the page
CELL = W / (sweater.COLS * REPEAT)
SIDE = 34.0  # red sweater showing either side of the patch
PAD = 20.0  # inside the patch
SIZE, LEAD = 10.5, 15.0
MAX_PAGES = 12
ROOM = W - 2 * SIDE - 2 * PAD  # the width a line of text may take
INDENT = 14.0  # a bullet's text, after its star
HEM = 64.0  # the dark red strip at the bottom
STAR = "H"  # ZapfDingbats: a solid star, in red, for each bullet


# Helvetica's widths (thousandths of the type size) for printable ASCII, from its standard
# metrics; anything else counts as 556. Bold runs about 5% wider.
_WIDTHS = dict(zip(
    " !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~",
    [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, *[556] * 10, 278, 278, 584, 584,
     584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611,
     722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500,
     222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]))


def width(text: str, size: float = SIZE, bold: bool = False) -> float:
    return sum(_WIDTHS.get(c, 556) for c in text) * size / 1000 * (1.05 if bold else 1.0)


def _wrap(text: str, room: float, size: float = SIZE) -> list[str]:
    """Greedy word wrap to `room` points; a word too long for a line is cut."""
    out, line = [], ""
    for word in text.split(" "):
        trial = f"{line} {word}" if line else word
        if width(trial, size) <= room:
            line = trial
            continue
        if line:
            out.append(line)
        while width(word, size) > room:
            cut = len(word)
            while cut > 1 and width(word[:cut], size) > room:
                cut -= 1
            out.append(word[:cut])
            word = word[cut:]
        line = word
    out.append(line)
    return out


def _rgb(colour: str) -> str:
    return " ".join(f"{int(colour[i:i + 2], 16) / 255:.3f}" for i in (1, 3, 5))


def _hex(text: str) -> str:
    """Text as a PDF hex string in WinAnsi: controls dropped, the rest mapped or '?'."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c)[0] != "C")
    return "<" + text.encode("cp1252", "replace").hex() + ">"


def _rows(rows: list[str], top_y: float) -> list[str]:
    """Knit rows as filled rectangles, runs of one colour merged; returns drawing ops."""
    ops = []
    for r, pattern in enumerate(rows):
        line = pattern * REPEAT
        y = top_y - (r + 1) * CELL
        x = 0
        while x < len(line):
            c, n = line[x], 1
            while x + n < len(line) and line[x + n] == c:
                n += 1
            ops.append(f"{_rgb(sweater.COLOURS[c])} rg {x * CELL:.2f} {y:.2f} {n * CELL + 0.05:.2f} {CELL + 0.05:.2f} re f")
            x += n
    return ops


def _text(x: float, y: float, text: str, font: str = "F1", size: float = SIZE, colour: str = sweater.INK) -> str:
    return f"BT /{font} {size} Tf {_rgb(colour)} rg 1 0 0 1 {x:.2f} {y:.2f} Tm {_hex(text)} Tj ET"


def _centre(y: float, text: str, font: str, size: float, colour: str) -> str:
    return _text(max(SIDE, (W - width(text, size, bold=font == "F2")) / 2), y, text, font, size, colour)


def _circle(cx: float, cy: float, r: float, colour: str) -> str:
    k = 0.5523 * r
    return (f"{_rgb(colour)} rg {cx + r:.2f} {cy:.2f} m "
            f"{cx + r:.2f} {cy + k:.2f} {cx + k:.2f} {cy + r:.2f} {cx:.2f} {cy + r:.2f} c "
            f"{cx - k:.2f} {cy + r:.2f} {cx - r:.2f} {cy + k:.2f} {cx - r:.2f} {cy:.2f} c "
            f"{cx - r:.2f} {cy - k:.2f} {cx - k:.2f} {cy - r:.2f} {cx:.2f} {cy - r:.2f} c "
            f"{cx + k:.2f} {cy - r:.2f} {cx + r:.2f} {cy - k:.2f} {cx + r:.2f} {cy:.2f} c f")


def _lines(text: str) -> list[tuple[str, str]]:
    """(kind, words) per printed line: 'bullet', 'more' (a bullet's next lines), 'head' or 'text'."""
    out: list[tuple[str, str]] = []
    for raw in text.split("\n"):
        if not raw.strip():
            out.append(("text", ""))
            continue
        bullet = raw.startswith("- ")
        body = " ".join((raw[2:] if bullet else raw).split())
        wrapped = _wrap(body, ROOM - (INDENT if bullet else 0))
        if bullet:
            out += [("bullet", wrapped[0])] + [("more", w) for w in wrapped[1:]]
        else:
            kind = "head" if raw.rstrip().endswith(":") and width(body, SIZE + 1, bold=True) <= ROOM else "text"
            out += [(kind, w) for w in wrapped]
    return out


def _patch(first: bool) -> tuple[float, float]:
    """Top and bottom of the white patch on a page."""
    top = H - len(sweater.band_rows(top=True) if first else sweater.band_rows(top=False)) * CELL
    top -= 80 if first else 18
    return top, HEM + len(sweater.band_rows(top=False)) * CELL + 18


def capacity(first: bool) -> int:
    """How many printed lines fit in a page's patch."""
    top, bottom = _patch(first)
    return int((top - PAD - SIZE - (bottom + PAD)) // LEAD) + 1


def _page(first: bool, lines: list[tuple[str, str]], title: str, subtitle: str, page: int, pages: int) -> str:
    """One page's drawing ops."""
    ops = [f"{_rgb(sweater.RED)} rg 0 0 {W} {H} re f"]
    ops += _rows(sweater.band_rows(top=True) if first else sweater.band_rows(top=False)[::-1], H)
    patch_top, patch_bottom = _patch(first)
    if first:
        ops.append(_centre(patch_top + 40, title, "F2", 28, sweater.GOLD))
        ops.append(_centre(patch_top + 18, subtitle, "F1", 11, sweater.SNOW))
    ops.append(f"{_rgb(sweater.PAPER)} rg {SIDE} {patch_bottom:.2f} {W - 2 * SIDE} {patch_top - patch_bottom:.2f} re f")
    ops.append(f"{_rgb(sweater.GREEN)} RG 4 w [9 6] 0 d {SIDE + 2} {patch_bottom + 2:.2f} {W - 2 * SIDE - 4} "
               f"{patch_top - patch_bottom - 4:.2f} re S [] 0 d")
    x, ty = SIDE + PAD, patch_top - PAD - SIZE
    for kind, words in lines[:capacity(first)]:
        if kind == "bullet":
            ops.append(_text(x, ty, STAR, "F3", 8, sweater.RED))
            ops.append(_text(x + INDENT, ty, words))
        elif kind == "more":
            ops.append(_text(x + INDENT, ty, words))
        elif kind == "head":
            ops.append(_text(x, ty, words, "F2", SIZE + 1, sweater.RED_DARK))
        elif words:
            ops.append(_text(x, ty, words))
        ty -= LEAD
    bottom_rows = sweater.band_rows(top=False)
    ops += _rows(bottom_rows, HEM + len(bottom_rows) * CELL)
    ops.append(f"{_rgb(sweater.RED_DARK)} rg 0 0 {W} {HEM} re f")
    ops.append(_circle(W / 2, HEM - 16, 9, sweater.GOLD))
    ops.append(_centre(HEM - 40, "This digest is wearing a sweater. The .txt beside it says exactly the same.",
                       "F1", 8.5, sweater.SNOW))
    ops.append(_centre(HEM - 52, f"Unshakeable  |  page {page} of {pages}", "F1", 8.5, sweater.SNOW))
    return "\n".join(ops)


NOTE = [("text", ""), ("text", "That's as much as fits here; the rest is in the .txt beside this file.")]


def render(text: str, title: str = "Your digest", subtitle: str = "knitted by your assistant") -> bytes:
    """The knitted PDF of a plain-text digest: as many pages as it needs, MAX_PAGES at most."""
    rest, chunks = _lines(text), []
    while rest or not chunks:
        cap = capacity(first=not chunks)
        if len(chunks) == MAX_PAGES - 1 and len(rest) > cap:
            chunks.append(rest[:cap - len(NOTE)] + NOTE)
            break
        chunks.append(rest[:cap])
        rest = rest[cap:]
    streams = [_page(i == 0, c, title, subtitle, i + 1, len(chunks)) for i, c in enumerate(chunks)]
    return _assemble(streams, title)


def _assemble(streams: list[str], title: str) -> bytes:
    objs: list[bytes] = []
    n_pages = len(streams)
    page_ids = [6 + 2 * i for i in range(n_pages)]
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Count {n_pages} /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] >>".encode())
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /ZapfDingbats >>")
    for i, ops in enumerate(streams):
        body = zlib.compress(ops.encode("latin-1"))
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {W:g} {H:g}] /Contents {page_ids[i] + 1} 0 R "
                    f"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> >>".encode())
        objs.append(f"<< /Length {len(body)} /Filter /FlateDecode >>\nstream\n".encode() + body + b"\nendstream")
    objs.append(f"<< /Title {_hex(title)} /Producer {_hex('Unshakeable')} >>".encode())
    info = len(objs)
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
