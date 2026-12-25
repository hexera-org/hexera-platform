# Responsibility: Word and email attachments are read in time linear in their size - their text is the same, and missing closing tags cost nothing extra.
from __future__ import annotations

import io
import time
import zipfile

from meshpipeline.application import chat_attachments as ca


def _docx(body: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(ca.DOCX_BODY, body)
    return buf.getvalue()


def test_a_word_document_reads_its_paragraphs_tabs_and_breaks():
    body = (b'<w:document><w:body><w:p w:rsidR="1"><w:pPr/><w:r><w:t>Inlet</w:t></w:r><w:r><w:tab/>'
            b'<w:t xml:space="preserve"> 5 m/s &amp; up</w:t></w:r></w:p><w:p/>'
            b'<w:p><w:r><w:t>one</w:t><w:br/><w:t>two</w:t></w:r></w:p>'
            b'<w:tbl><w:tc><w:p><w:r><w:t>cell</w:t></w:r></w:p></w:tc></w:tbl></w:body></w:document>')
    got = ca.read_docx(_docx(body))
    assert got.text == "Inlet\t 5 m/s & up\none\ntwo\ncell"


def test_a_word_document_of_unclosed_paragraphs_is_read_in_linear_time():
    body = b"<w:p ><w:t>x" * 400_000 + b"<w:p><w:t>end</w:t></w:p>"
    t0 = time.time()
    ca.read_docx(_docx(body))
    assert time.time() - t0 < 5


def test_html_mail_bodies_are_stripped_in_linear_time():
    assert ca._html_text("<p>Hi <b>there</b></p><script>x()</script><STYLE>p{}</STYLE>ok") \
        .split() == ["Hi", "there", "ok"]
    t0 = time.time()
    ca._html_text("<script " * 200_000)
    ca._html_text("<a " * 200_000)
    ca._html_text("<style>" * 200_000 + "x")
    assert time.time() - t0 < 5


def test_an_email_still_reads():
    mail = ("From: a@example.com\nTo: b@example.com\nSubject: drag\n"
            "Content-Type: text/html\n\n<p>Use <b>10 m/s</b></p><script>bad()</script>\n")
    text = ca.email_text(mail)
    assert text is not None and "10 m/s" in text and "bad()" not in text
