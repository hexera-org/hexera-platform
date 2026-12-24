#!/usr/bin/env python3
# Fuzz the 3MF zip guard (cad/ingest/limits.zip_refusal): the zip-bomb / zip-slip / encrypted-entry
# check that runs on an uploaded .3mf before it is read. Fed fuzzed bytes opened as a zip directory.
import atheris

with atheris.instrument_imports():
    import sys
    import io
    import zipfile
    from meshpipeline.cad.ingest import limits

from _common import EXPECTED


def one(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            limits.zip_refusal(zf)
    except EXPECTED:
        pass


def main() -> None:
    atheris.Setup(sys.argv, lambda d: one(bytes(d)))
    atheris.Fuzz()


if __name__ == "__main__":
    main()
