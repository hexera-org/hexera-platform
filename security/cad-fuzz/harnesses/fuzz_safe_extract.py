#!/usr/bin/env python3
# Fuzz the untrusted-archive extractor (sandbox/safe_extract). Two surfaces:
#   1. _safe_member_path: the path-traversal / absolute-path / depth guard, fed fuzzed member names.
#   2. safe_extract_tar: a fuzzed gzip-tar byte stream extracted into a scratch dir.
# A path that resolves OUTSIDE the destination without being rejected would be a zip-slip finding;
# an unbounded expansion / hang would be a decompression-bomb finding.
import atheris

with atheris.instrument_imports():
    import sys
    import io
    import tempfile
    from pathlib import Path
    from meshpipeline.sandbox import safe_extract

from _common import EXPECTED

LIMITS = safe_extract.default_limits()


def one(data: bytes) -> None:
    fdp = atheris.FuzzedDataProvider(data)
    mode = fdp.ConsumeIntInRange(0, 1)
    if mode == 0:
        # path-guard: fuzzed member name must never resolve outside dest
        name = fdp.ConsumeUnicodeNoSurrogates(512)
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)
            try:
                target = safe_extract._safe_member_path(dest, name, LIMITS)
            except EXPECTED:
                return
            # INVARIANT: an accepted target is confined to dest. Breaking this = zip-slip.
            rt = target.resolve()
            dr = dest.resolve()
            assert rt == dr or dr in rt.parents, f"escaped dest: {name!r} -> {target}"
    else:
        # full extraction of fuzzed tar bytes into a scratch dir
        with tempfile.TemporaryDirectory() as d:
            try:
                safe_extract.safe_extract_tar(fileobj=io.BytesIO(bytes(fdp.ConsumeBytes(1 << 20))),
                                              dest=Path(d) / "ws", limits=LIMITS)
            except EXPECTED:
                pass


def main() -> None:
    atheris.Setup(sys.argv, one)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
