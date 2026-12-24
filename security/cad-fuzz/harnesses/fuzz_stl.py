#!/usr/bin/env python3
# Fuzz the STL reader (cad/stl_io): layout detection + triangle read of untrusted .stl bytes.
# An ASCII/binary confusion or an unbounded triangle claim should be a bounded refusal, not a
# MemoryError/hang.
import atheris

with atheris.instrument_imports():
    import sys
    import tempfile
    from pathlib import Path
    from meshpipeline.cad import stl_io

from _common import EXPECTED


def one(data: bytes) -> None:
    with tempfile.NamedTemporaryFile(suffix=".stl", delete=True) as fh:
        fh.write(data)
        fh.flush()
        p = Path(fh.name)
        try:
            stl_io.stl_layout(data[:256], len(data))
            stl_io.read_stl_triangles(p)
        except EXPECTED:
            pass


def main() -> None:
    atheris.Setup(sys.argv, lambda d: one(bytes(d)))
    atheris.Fuzz()


if __name__ == "__main__":
    main()
