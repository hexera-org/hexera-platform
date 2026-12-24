#!/usr/bin/env python3
# Fuzz the DXF reader (cad/ingest/dxf): tag parsing + mesh reconstruction from untrusted .dxf bytes.
import atheris

with atheris.instrument_imports():
    import sys
    import tempfile
    from pathlib import Path
    from meshpipeline.cad.ingest import dxf

from _common import EXPECTED


def one(data: bytes) -> None:
    with tempfile.NamedTemporaryFile(suffix=".dxf", delete=True) as fh:
        fh.write(data)
        fh.flush()
        p = Path(fh.name)
        try:
            dxf.looks_like_dxf(data[:256])
            dxf.read_dxf(p)
        except EXPECTED:
            pass


def main() -> None:
    atheris.Setup(sys.argv, lambda d: one(bytes(d)))
    atheris.Fuzz()


if __name__ == "__main__":
    main()
