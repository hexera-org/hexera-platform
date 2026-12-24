# Responsibility: The rules of an attached file that need no library, the store or the database (application/chat_attachments, NOTE-16): what its bytes are, the name the user sees, and the public row a message or note carries.
# Owns: nothing of its own - each definition is chat_attachments' own, moved here unchanged so the Rust front door can run the same rules (rust/chat-attachment-rules-rs; chat_attachments imports them back, and every caller reads them there).
# Boundaries: pure - no store, no database, no clock; whether a zipped file is a Word document is read from its archive (zipfile), which only Python reads.
# Collaborates with: application/chat_attachments (the reads, the keeping, the route's accept), rust/app units/chat_attachments.rs.
"""THE PURE RULES OF THE USER'S ATTACHMENTS (docs/RULES.md NOTE-16), moved unchanged out of application/chat_attachments."""
from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Mapping
from typing import Any

#: A Word file: where its text is, how large that part may be, and its type.
DOCX_BODY = "word/document.xml"
DOCX_XML_MAX_BYTES = 30 * 1024 * 1024
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


# #
# checking by bytes
# #

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_MARKUP = re.compile(rb"^\s*<(?:!doctype|html|svg|\?xml|script|head|body|iframe)", re.IGNORECASE)


def _is_docx(data: bytes) -> bool:
    if not data.startswith(b"PK\x03\x04"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return DOCX_BODY in z.namelist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return False


def sniff(data: bytes) -> str | None:
    """What the bytes are - "png" / "jpeg" / "webp" / "pdf" / "docx" / "text" - or None. Never the name."""
    if _is_docx(data):
        return "docx"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:1024].lstrip().startswith(b"%PDF-"):
        return "pdf"
    if b"\x00" in data or _MARKUP.match(data[:2048].lstrip(b"\xef\xbb\xbf")):
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    # text is words: a control character other than a tab, a line end or a page break means binary (an archive's
    # "PK" and two control bytes, an executable's header) whatever it decodes to
    if _CONTROL.search(text):
        return None
    return "text"


def clean_name(name: Any, fallback: str = "pasted.png") -> str:
    """The name the user sees: the last part of what the browser sent, no control characters, at most 120 long."""
    base = re.split(r"[\\/]", str(name or ""))[-1]
    base = "".join(ch for ch in base if ch.isprintable()).strip()
    return base[:120] or fallback


#: The row a message or note carries and the browser is sent: never an object key, a hash or the bytes.
PUBLIC_KEYS = ("id", "kind", "name", "mime", "bytes", "pages", "chars", "cut", "width", "height")


def public(attachment_id: str, entry: Mapping) -> dict:
    return {"id": attachment_id, **{k: entry[k] for k in PUBLIC_KEYS[1:] if entry.get(k) is not None}}


def sniffed(data: bytes) -> str | None:
    """sniff(), with anything zipped ("PK\\x03\\x04") told as "zip": whether a zipped file is a Word document is read
    from its archive (zipfile), which the Rust front door leaves to Python's own read (the geometry service's
    `attachment_read`, rust/app units/chat_attachments.rs) with every other file that is read."""
    return "zip" if data.startswith(b"PK\x03\x04") else sniff(data)


__all__ = ["clean_name", "public", "sniffed"]
