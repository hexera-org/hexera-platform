# Responsibility: Refuse an OpenFOAM case that would execute code while being parsed.
# Boundaries: a scan before any mesher starts: a dictionary is data, and parse-time directives make it a program.
from __future__ import annotations

import gzip
import re
import zlib
from pathlib import Path

# Files OpenFOAM does NOT dictionary-parse: geometry + mesh DATA (often binary). Scanning these for
# text directives is meaningless and failing closed on their (legitimate) binary content would break
# every real case, so they are skipped. The `#include` vector lives only in DICTIONARIES.
_DATA_SUFFIXES = frozenset({".stl", ".obj", ".eMesh", ".fms", ".ftr", ".nas", ".vtk", ".vtp", ".vtu",
                            ".png", ".jpg"})
_DATA_DIRS = frozenset({"polyMesh", "extendedFeatureEdgeMesh"})
# Foreign geometry formats read by their own (non-dictionary) readers. surfaceFeatureExtract writes
# Wavefront `.obj` previews into extendedFeatureEdgeMesh/, and their `#` comment lines are not
# OpenFOAM directives, so these are never header-scanned even inside a data dir.
_FOREIGN_SUFFIXES = frozenset({".stl", ".obj", ".nas", ".vtk", ".vtp", ".vtu", ".png", ".jpg"})

# active-directive lexical patterns (applied AFTER comment stripping; string contents are kept, so a
# directive-looking string fails closed rather than slipping through).
#   any preprocessor directive or verbatim code block: '#', optional whitespace, an identifier or '{'.
_HASH_DIRECTIVE = re.compile(r"#\s*[A-Za-z{]")
#   library / dynamic-code loading / shell-running keywords, as whole dictionary keywords.
_LIB_DIRECTIVE = re.compile(
    r"(?<![A-Za-z0-9_])(libs|dynamicCode|coded[A-Za-z0-9_]*|codeStream|systemCall|"
    r"executeCalls|writeCalls|endCalls|allowSystemOperations)(?![A-Za-z0-9_])")

_MAX_BYTES = 8 * 1024 * 1024   # bounded read - an authored dict far larger than this is itself suspect


class _Unterminated(ValueError):
    pass


def _strip_comments(text: str) -> str:
    """Drop // and /* */ comments the way the OpenFOAM tokenizer sees them: never inside a "string".
    A string or block comment left open fails closed (raises _Unterminated)."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                raise _Unterminated("string")
            out.append(text[i:j + 1])
            i = j + 1
        elif c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            out.append(" ")
            i = n if j < 0 else j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            if j < 0:
                raise _Unterminated("comment")
            out.append(" ")
            i = j + 2
        else:
            j = i + 1
            while j < n and text[j] not in '"/':
                j += 1
            out.append(text[i:j])
            i = j
    return "".join(out)


def _is_data_file(rel: Path) -> bool:
    if rel.suffix in _DATA_SUFFIXES:
        return True
    return any(part in _DATA_DIRS for part in rel.parts)


def _read_bounded(f: Path, compressed: bool, cap: int = _MAX_BYTES) -> bytes | None:
    """The file's bytes (inflated when gzip), or None when they would exceed `cap`."""
    if not compressed:
        return f.read_bytes()
    try:
        with gzip.open(f, "rb") as g:
            data = g.read(cap + 1)
    except (EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise OSError("bad gzip") from exc
    return None if len(data) > cap else data


def _scan_mesh_header(f: Path, rel: Path, compressed: bool) -> str | None:
    """polyMesh / feature-edge files are data, but OpenFOAM parses their text head (the FoamFile header,
    and the whole of small ascii files such as `boundary`) as a dictionary. Scan the text up to the
    first NUL byte (where binary data begins), bounded."""
    try:
        if compressed:
            with gzip.open(f, "rb") as g:
                raw = g.read(_MAX_BYTES)
        else:
            with open(f, "rb") as fh:
                raw = fh.read(_MAX_BYTES)
    except (OSError, EOFError, gzip.BadGzipFile, zlib.error):
        return f"{rel} could not be read - refusing"
    head = raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
    if '"' in head:
        # binary payloads can hold stray quote bytes; do not let string handling hide the head
        head = head.replace('"', " ")
    try:
        body = _strip_comments(head)
    except _Unterminated:
        body = head
    if _HASH_DIRECTIVE.search(body) or _LIB_DIRECTIVE.search(body):
        return (f"{rel} contains an active OpenFOAM directive in its header - code/include "
                "directives are not allowed in authored case files")
    return None


def _scan_one(f: Path, ws: Path) -> str | None:
    rel = f.relative_to(ws)
    # symlink escape: a link in a dict tree that resolves outside the workspace could redirect a
    # native read (or an #include target) outside our confinement - refuse it.
    try:
        real = f.resolve()
        if not real.is_relative_to(ws.resolve()):
            return f"{rel} resolves outside the workspace - refusing (possible symlink escape)"
    except (OSError, RuntimeError):
        return f"{rel} could not be resolved safely - refusing"
    # OpenFOAM transparently reads `name.gz` when `name` is absent, so a compressed dictionary is
    # still a dictionary: scan its (bounded) inflated text. Compressed geometry stays data.
    compressed = rel.suffix == ".gz"
    inner = rel.with_suffix("") if compressed else rel
    if inner.suffix in _FOREIGN_SUFFIXES:
        return None                      # foreign geometry format, never dictionary-parsed
    if _is_data_file(inner):
        if any(part in _DATA_DIRS for part in inner.parts):
            return _scan_mesh_header(f, rel, compressed)
        return None                      # geometry DATA, not a dictionary - not an injection vector
    try:
        if f.stat().st_size > _MAX_BYTES:
            return f"{rel} is larger than the {_MAX_BYTES} byte scan cap - refusing"
        raw = _read_bounded(f, compressed)
    except OSError:
        return f"{rel} could not be read - refusing"
    if raw is None:
        return f"{rel} inflates past the {_MAX_BYTES} byte scan cap - refusing"
    # fail CLOSED: an authored dictionary that is not valid UTF-8 text (embedded NULs / binary) is
    # not something a renderer produces, and we will not hand it unscanned to the parser.
    if b"\x00" in raw:
        return f"{rel} is binary where a dictionary is expected - refusing"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return f"{rel} is not decodable text where a dictionary is expected - refusing"
    try:
        body = _strip_comments(text)
    except _Unterminated as exc:
        return f"{rel} has an unterminated {exc} - refusing"
    if _HASH_DIRECTIVE.search(body):
        return (f"{rel} contains an active OpenFOAM preprocessor directive (#…) - code/include "
                "directives are not allowed in authored case dictionaries")
    m = _LIB_DIRECTIVE.search(body)
    if m:
        return (f"{rel} contains an active '{m.group(1)}' directive - dynamic library/code loading "
                "is not allowed in authored case dictionaries")
    return None


def scan_case_dicts(workspace) -> str | None:
    ws = Path(workspace)
    for root in ("system", "constant"):
        d = ws / root
        if not d.exists():
            continue
        for f in sorted(d.rglob("*")):
            # a symlinked DIRECTORY that escapes is caught when we resolve its files; skip plain dirs
            if f.is_dir() and not f.is_symlink():
                continue
            if f.is_dir():
                # symlinked directory - check it does not escape
                try:
                    if not f.resolve().is_relative_to(ws.resolve()):
                        return f"{f.relative_to(ws)} is a symlinked directory resolving outside the workspace - refusing"
                except (OSError, RuntimeError):
                    return f"{f.relative_to(ws)} could not be resolved safely - refusing"
                continue
            reason = _scan_one(f, ws)
            if reason:
                return reason
    return None
