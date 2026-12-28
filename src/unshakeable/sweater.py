"""The agent's emails wear an ugly Christmas sweater.

Each email the agent writes goes out with two bodies: the plain text, exactly as before,
and this HTML version of the same words, knitted. A band of red-and-white zigzags, a row
of snowflakes and little trees, Comic Sans, a white patch with green stitching, and a
gold pom-pom footer. It's the agent's interface, so it gets the same care as its rules.

It is built so that it can't become a way in:
  - every piece of text is HTML-escaped, mail-borne or not;
  - the only links are to Box files and folders, found by a strict pattern;
  - no images, no scripts, no remote fonts, no tracking: tables, colour and type only.

Who gets it is the owner's choice in owner.json ("sweater"): "owner" (the default: the
digest, command replies and notes to the owner), "everyone" (contacts' and strangers'
template replies too), or "off".
"""

from __future__ import annotations

import html
import re

RED, RED_DARK, GREEN, GOLD, SNOW, PAPER, INK = "#c8102e", "#8a0a1f", "#0f6b3b", "#ffc013", "#eef3f5", "#ffffff", "#0a0a0a"
FONT = "'Comic Sans MS','Comic Neue','Chalkboard SE','Comic Sans',cursive"
COLS, CELL = 56, 10  # the knit: 56 stitches of 10px, 560px wide

COLOURS = {"R": RED, "W": SNOW, "G": GREEN, "Y": GOLD, "D": RED_DARK}

SNOWFLAKE = ["...W...", ".W.W.W.", "..WWW..", "WWWWWWW", "..WWW..", ".W.W.W.", "...W..."]
TREE = ["...Y...", "..GGG..", ".GGGGG.", "..GGG..", ".GGGGG.", "GGGGGGG", "...D..."]

LINK = re.compile(r"https://app\.box\.com/(?:file|folder)/\d{1,20}")
MODES = ("off", "owner", "everyone")


def _zigzag(rows: int = 4, ground: str = "R", stitch: str = "W") -> list[str]:
    return ["".join(stitch if abs(x % 6 - 3) == y else ground for x in range(COLS)) for y in range(rows)]


def _motifs() -> list[str]:
    out = []
    for y in range(7):
        row = ""
        for i in range(COLS // 14):
            row += SNOWFLAKE[y].replace(".", "R") + "R" * 7 if i % 2 == 0 else TREE[y].replace(".", "R") + "R" * 7
        out.append(row[:COLS].ljust(COLS, "R"))
    return out


def _row(pattern: str) -> str:
    """One row of stitches, runs of one colour merged into one cell."""
    cells, x = [], 0
    while x < len(pattern):
        c, n = pattern[x], 1
        while x + n < len(pattern) and pattern[x + n] == c:
            n += 1
        cells.append(f'<td colspan="{n}" width="{n * CELL}" height="{CELL}" bgcolor="{COLOURS[c]}" '
                     f'style="font-size:0;line-height:0;">&#8203;</td>')
        x += n
    return "<tr>" + "".join(cells) + "</tr>"


def _studs() -> list[str]:
    """A green stripe with gold studs."""
    return ["G" * COLS, "".join("Y" if x % 4 == 1 else "G" for x in range(COLS)), "G" * COLS]


def band_rows(top: bool = True) -> list[str]:
    """The knit as rows of colour letters, top band or bottom band. The HTML and the PDF draw the same rows."""
    zig = _zigzag()
    if top:
        return zig + _studs() + ["R" * COLS] + _motifs() + ["R" * COLS] + _studs() + zig[::-1]
    return _studs() + zig[::-1]


def band(top: bool = True) -> str:
    rows = band_rows(top)
    head = "".join(f'<td width="{CELL}" style="font-size:0;line-height:0;"></td>' for _ in range(COLS))
    return (f'<table role="presentation" width="{COLS * CELL}" cellpadding="0" cellspacing="0" border="0" '
            f'style="border-collapse:collapse;table-layout:fixed;">'
            f'<tr style="height:0;">{head}</tr>' + "".join(_row(r) for r in rows) + "</table>")


def _inline(text: str) -> str:
    """Escape one line, then turn Box links (and only Box links) into buttons-ish links."""
    out, last = [], 0
    for m in LINK.finditer(text):
        out.append(html.escape(text[last:m.start()]))
        out.append(f'<a href="{m.group(0)}" style="color:{RED};font-weight:bold;">open in Box</a>')
        last = m.end()
    out.append(html.escape(text[last:]))
    return "".join(out)


def _body(text: str) -> str:
    blocks, items = [], []

    def flush():
        if items:
            rows = "".join(
                f'<tr><td valign="top" style="padding:3px 10px 3px 0;color:{RED};font-size:18px;">&#10052;</td>'
                f'<td style="padding:3px 0;font-family:{FONT};font-size:16px;line-height:1.5;color:{INK};">{i}</td></tr>'
                for i in items)
            blocks.append(f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
                          f'style="margin:0 0 12px 0;">{rows}</table>')
            items.clear()

    for line in text.split("\n"):
        if line.startswith("- "):
            items.append(_inline(line[2:]))
            continue
        flush()
        if line.strip():
            blocks.append(f'<p style="margin:0 0 12px 0;font-family:{FONT};font-size:16px;line-height:1.5;color:{INK};">'
                          f"{_inline(line)}</p>")
    flush()
    return "".join(blocks)


def render(text: str, title: str, signer: str = "your assistant") -> str:
    """The knitted HTML version of a plain-text email. `title` and `signer` are escaped too."""
    t, s = html.escape(title), html.escape(signer)
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="color-scheme" content="light">
<title>{t}</title></head>
<body style="margin:0;padding:0;background:{GREEN};">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{GREEN}" style="background:{GREEN};">
<tr><td align="center" style="padding:24px 8px;">
<table role="presentation" width="{COLS * CELL}" cellpadding="0" cellspacing="0" border="0" bgcolor="{RED}" style="background:{RED};max-width:{COLS * CELL}px;">
<tr><td>{band(top=True)}</td></tr>
<tr><td align="center" style="padding:18px 20px 6px 20px;font-family:{FONT};font-size:30px;line-height:1.15;font-weight:bold;color:{GOLD};">{t}</td></tr>
<tr><td align="center" style="padding:0 20px 18px 20px;font-family:{FONT};font-size:14px;color:{SNOW};">&#10052; knitted by {s} &#10052;</td></tr>
<tr><td style="padding:0 18px 22px 18px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{PAPER}" style="background:{PAPER};border:4px dashed {GREEN};">
<tr><td style="padding:22px 22px 12px 22px;">{_body(text)}</td></tr></table>
</td></tr>
<tr><td>{band(top=False)}</td></tr>
<tr><td align="center" bgcolor="{RED_DARK}" style="padding:14px 20px;font-family:{FONT};font-size:13px;line-height:1.5;color:{SNOW};">
<div style="width:30px;height:30px;border-radius:15px;background:{GOLD};margin:0 auto 10px auto;font-size:0;line-height:0;">&#8203;</div>
This email is wearing a sweater. The plain-text version says exactly the same.<br>
Unshakeable: a personal agent on Fly.io Sprites that strangers can email and can't hijack.
</td></tr>
</table></td></tr></table></body></html>"""


def wanted(mode: str, to_owner: bool) -> bool:
    mode = mode if mode in MODES else "owner"
    return mode == "everyone" or (mode == "owner" and to_owner)
