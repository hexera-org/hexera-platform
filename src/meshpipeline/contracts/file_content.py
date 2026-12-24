# Responsibility: One digest of what a file says, the same for the same part staged twice.
# Boundaries: reads the file, changes nothing. A STEP file's header names the moment it was WRITTEN (FILE_NAME's time stamp):
#   the same shape staged again an hour later is the same content. Found on the lab (RUN-4, 28 Oct): a new owner re-staging the
#   job's CAD saw a "different" payload, by its time stamp alone, and could not adopt the run the lost worker had started.
# Collaborates with: application/native_submission.workspace_digest, engines/fea_engineer (whether a part was read already).
from __future__ import annotations

import hashlib
import re
from pathlib import Path

_STEP_STAMP = re.compile(rb"(FILE_NAME\s*\(\s*'(?:[^']|'')*'\s*,\s*)'[^']*'")
_PIECE = 1 << 20


def content_sha256(path: str | Path) -> str:
    path, h = Path(path), hashlib.sha256()
    with open(path, "rb") as f:
        first = f.read(_PIECE)          # (a STEP header is a few hundred characters)
        if path.suffix.lower() in (".step", ".stp"):
            head, sep, rest = first.partition(b"ENDSEC;")
            first = _STEP_STAMP.sub(rb"\1''", head, count=1) + sep + rest
        h.update(first)
        for piece in iter(lambda: f.read(_PIECE), b""):
            h.update(piece)
    return h.hexdigest()


__all__ = ["content_sha256"]
