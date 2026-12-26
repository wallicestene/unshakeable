"""The words in a Library PDF or Word file: read only in a Reader fork, with limits."""

import base64
import io
import json
import threading
import urllib.error
import urllib.request
import zipfile

import pytest

from unshakeable import extract, reader
from unshakeable.extract import ExtractError


def make_pdf(lines):
    """A real one-page PDF with these lines of text."""
    content = "BT /F1 12 Tf 72 720 Td 14 TL " + " ".join(f"({ln}) Tj T*" for ln in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def make_docx(body):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document xmlns:w="w"><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


LEASE_DOCX = make_docx(
    "<w:p><w:r><w:t>Lease &amp; deposit</w:t><w:tab/><w:t xml:space=\"preserve\">KES 40,000</w:t></w:r></w:p>"
    "<w:p><w:r><w:t>Notice period: two months</w:t></w:r></w:p>"
)


def test_a_pdf_gives_its_words_and_page_count():
    out = extract.extract(make_pdf(["Car insurance 2027", "Renews on 15 March 2027"]))
    assert out["kind"] == "pdf" and out["pages"] == 1 and out["truncated"] is False
    assert "Car insurance 2027" in out["text"] and "Renews on 15 March 2027" in out["text"]


def test_a_word_file_gives_its_paragraphs():
    out = extract.extract(LEASE_DOCX)
    assert out == {"kind": "docx", "text": "Lease & deposit KES 40,000\nNotice period: two months", "pages": None, "truncated": False}


def test_the_kind_comes_from_the_bytes_never_the_name():
    assert extract.kind_of(make_pdf(["x"])) == "pdf"
    assert extract.kind_of(LEASE_DOCX) == "docx"
    other_zip = io.BytesIO()
    with zipfile.ZipFile(other_zip, "w") as z:
        z.writestr("xl/workbook.xml", "<x/>")
    for data in (b"hello", b"MZ\x90\x00", other_zip.getvalue(), b"PK\x03\x04 not a zip"):
        assert extract.kind_of(data) is None
        with pytest.raises(ExtractError, match="not a PDF or Word file"):
            extract.extract(data)


def test_an_encrypted_pdf_is_refused():
    from pypdf import PdfWriter

    w = PdfWriter(clone_from=io.BytesIO(make_pdf(["secret"])))
    w.encrypt("pw")
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(ExtractError, match="encrypted"):
        extract.extract(buf.getvalue())


def test_entity_tricks_in_a_word_file_expand_to_nothing():
    lol = "<!DOCTYPE d [<!ENTITY a \"aaaaaaaaaa\"><!ENTITY b \"&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;\">]>"
    out = extract.extract(make_docx(lol + "<w:p><w:r><w:t>&b;&b;&b;</w:t></w:r></w:p>"))
    assert out["text"] == "&b;&b;&b;"


def test_a_zip_bomb_is_refused_before_it_is_unpacked(monkeypatch):
    monkeypatch.setattr(extract, "MAX_XML", 200)
    bomb = make_docx("<w:p><w:r><w:t>" + "a" * 5000 + "</w:t></w:r></w:p>")
    opened = []
    real_open = zipfile.ZipFile.open
    monkeypatch.setattr(zipfile.ZipFile, "open", lambda self, *a, **k: opened.append(a) or real_open(self, *a, **k))
    with pytest.raises(ExtractError, match="too big"):
        extract.extract(bomb)
    assert opened == []  # refused on the size it declares, never unpacked


def test_output_is_plain_words_and_capped(monkeypatch):
    assert extract.clean("Pay\u202e now\x00 \t\t here\r\n\n\n\nok\ufeff") == ("Pay now here\n\nok", False)
    monkeypatch.setattr(extract, "MAX_CHARS", 10)
    assert extract.clean("0123456789abc") == ("0123456789", True)


def test_a_file_too_big_is_refused_unread(monkeypatch):
    monkeypatch.setattr(extract, "MAX_BYTES", 10)
    for f in (extract.extract, extract.extract_limited):
        with pytest.raises(ExtractError, match="too big"):
            f(b"%PDF-" + b"x" * 20)


def test_the_limited_reader_runs_in_a_child_process():
    out = extract.extract_limited(make_pdf(["Hello from the child"]))
    assert out["kind"] == "pdf" and "Hello from the child" in out["text"]
    with pytest.raises(ExtractError, match="not a PDF or Word file"):
        extract.extract_limited(b"just some bytes")


def test_the_limited_reader_reports_a_crash_without_its_output(monkeypatch):
    class Done:
        returncode, stdout = -9, b""
    monkeypatch.setattr(extract.subprocess, "run", lambda *a, **k: Done())
    with pytest.raises(ExtractError, match=r"stopped \(exit -9\)"):
        extract.extract_limited(b"%PDF-1.4")


# ---- the Reader's /extract job -----------------------------------------------


def test_extract_file_checks_base64_and_caps_the_words():
    seen = []

    def read_file(data):
        seen.append(data)
        return {"kind": "pdf", "text": "w" * (extract.MAX_CHARS + 50), "pages": 2, "truncated": False}

    out = reader.extract_file({"data": base64.b64encode(b"%PDF-1.4 x").decode()}, read_file)
    assert seen == [b"%PDF-1.4 x"] and len(out["text"]) == extract.MAX_CHARS and out["pages"] == 2
    for bad in ({"data": "not base64!"}, {"data": "JVBE*Ri0="}, {"data": ""}, {}):  # "*" is skipped unless checked
        with pytest.raises(ExtractError):
            reader.extract_file(bad, read_file)


def _serve(read_file):
    from http.server import ThreadingHTTPServer

    srv = ThreadingHTTPServer(("127.0.0.1", 0), reader.make_handler("http://gw", "m", read_file=read_file))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _post(port, path, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _status_for_size(port, path, size):
    """Announce a body of this size and send none: the service must refuse on the header alone."""
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.putrequest("POST", path)
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", str(size))
    conn.endheaders()
    try:
        return conn.getresponse().status
    finally:
        conn.close()


def test_the_reader_service_extracts_and_refuses_what_it_cannot_read():
    def read_file(data):
        if data.startswith(b"%PDF"):
            return {"kind": "pdf", "text": "Notice period: two months", "pages": 1, "truncated": False}
        raise ExtractError("not a PDF or Word file")

    srv = _serve(read_file)
    try:
        port = srv.server_address[1]
        ok = json.dumps({"data": base64.b64encode(b"%PDF-1.4").decode()}).encode()
        assert _post(port, "/extract", ok) == (200, {"kind": "pdf", "text": "Notice period: two months", "pages": 1, "truncated": False})
        bad = json.dumps({"data": base64.b64encode(b"MZ").decode()}).encode()
        assert _post(port, "/extract", bad) == (422, {"error": "not a PDF or Word file"})
        # a file of a few MiB fits /extract; the mail jobs keep their 2 MiB limit
        big = json.dumps({"data": base64.b64encode(b"%PDF" + b"x" * (3 * 1024 * 1024)).decode()}).encode()
        assert _post(port, "/extract", big)[0] == 200
        assert _status_for_size(port, "/read", len(big)) == 413
        assert _status_for_size(port, "/extract", reader.MAX_EXTRACT_BODY + 1) == 413
    finally:
        srv.shutdown()
