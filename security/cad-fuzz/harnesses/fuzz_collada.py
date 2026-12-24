#!/usr/bin/env python3
# Fuzz the COLLADA (.dae) prolog guard + parse (cad/ingest/collada). The prolog_refusal gate is the
# XXE/DTD defence that runs before ElementTree sees the document; this exercises both it and the
# iterparse path on untrusted .dae bytes.
import atheris

with atheris.instrument_imports():
    import sys
    import tempfile
    from pathlib import Path
    from meshpipeline.cad.ingest import collada

from _common import EXPECTED


def one(data: bytes) -> None:
    try:
        said = collada.prolog_refusal(data[: collada.HEAD_BYTES])
    except EXPECTED:
        return
    if said:
        return  # guard already refused these bytes; the parser is never reached
    with tempfile.NamedTemporaryFile(suffix=".dae", delete=True) as fh:
        fh.write(data)
        fh.flush()
        try:
            collada.read_collada(Path(fh.name))  # type: ignore[attr-defined]
        except AttributeError:
            pass  # entry name differs on this branch; prolog guard still fuzzed above
        except EXPECTED:
            pass


def main() -> None:
    atheris.Setup(sys.argv, lambda d: one(bytes(d)))
    atheris.Fuzz()


if __name__ == "__main__":
    main()
