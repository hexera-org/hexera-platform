#!/usr/bin/env python3
# Fuzz the format sniffer (cad/ingest/sniff.sniff_format) - the first thing to read an upload's
# bytes, deciding what the file really is by content. Runs on every upload; a crash here is
# reachable pre-auth-of-content.
import atheris

with atheris.instrument_imports():
    import sys
    import tempfile
    from pathlib import Path
    from meshpipeline.cad.ingest import sniff

from _common import EXPECTED


def one(data: bytes) -> None:
    with tempfile.NamedTemporaryFile(delete=True) as fh:
        fh.write(data)
        fh.flush()
        try:
            s = sniff.sniff_format(Path(fh.name))
            sniff.native_suffix(s)
        except EXPECTED:
            pass


def main() -> None:
    atheris.Setup(sys.argv, lambda d: one(bytes(d)))
    atheris.Fuzz()


if __name__ == "__main__":
    main()
