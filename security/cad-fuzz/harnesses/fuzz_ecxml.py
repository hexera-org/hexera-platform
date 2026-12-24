#!/usr/bin/env python3
# Fuzz the ECXML reader (cad/ingest/ecxml.read_ecxml) - untrusted XML from an .ecxml upload.
# Targets the "safe XML" claim: no DTD, no entity expansion, bounded depth/count/size. A
# RecursionError, MemoryError or hang here would be an XML-bomb / unbounded-parse finding.
import atheris

with atheris.instrument_imports():
    import sys
    import tempfile
    from pathlib import Path
    from meshpipeline.cad.ingest import ecxml

from _common import EXPECTED


def one(data: bytes) -> None:
    with tempfile.NamedTemporaryFile(suffix=".ecxml", delete=True) as fh:
        fh.write(data)
        fh.flush()
        try:
            ecxml.read_ecxml(Path(fh.name))
        except EXPECTED:
            pass


def main() -> None:
    atheris.Setup(sys.argv, lambda d: one(bytes(d)))
    atheris.Fuzz()


if __name__ == "__main__":
    main()
