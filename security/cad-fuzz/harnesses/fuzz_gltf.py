#!/usr/bin/env python3
# Fuzz the glTF/GLB header+JSON parser reached by the upload content check (cad/ingest/limits).
# gltf_json() and gltf_refusal() take raw bytes straight from an uploaded .gltf/.glb.
import atheris

with atheris.instrument_imports():
    import sys
    from meshpipeline.cad.ingest import limits

from _common import EXPECTED


def one(data: bytes) -> None:
    try:
        limits.gltf_refusal(data)   # calls gltf_json internally; the self-containment + bomb checks
    except EXPECTED:
        pass


def main() -> None:
    atheris.Setup(sys.argv, lambda d: one(bytes(d)))
    atheris.Fuzz()


if __name__ == "__main__":
    main()
