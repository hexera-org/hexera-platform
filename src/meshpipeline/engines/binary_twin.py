# Responsibility: A case's mesh as OpenFOAM reads it fastest: the same polyMesh in a folder of its own beside the case, its lists in binary, for a tool that only reads the mesh (checkMesh).
# Boundaries: it changes nothing in the case but the sets the tool wrote, which it brings back; where no copy can be made the tool runs on the case itself.
# Collaborates with: engines/{bodyfit,snappy,cfmesh,netgen}/foam_exec.check_mesh, engines/cfd_cell_measures (read_once: a mesh just read is not read again).
"""checkMesh spent 6.4 of its 16.5 seconds on a 2.3 M-cell hex core mesh reading the mesh's text (22 Dec, lab); its report on
the binary copy is the same, line for line, and so are its sets. A number's text is read as the nearest double by both."""
from __future__ import annotations

import logging
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

_LISTS = ("points", "faces", "owner", "neighbour")
_HEAD = ('FoamFile\n{{\n    version     2.0;\n    format      binary;\n    arch        "LSB;label=32;scalar=64";\n'
         '    class       {cls};\n{note}    location    "constant/polyMesh";\n    object      {obj};\n}}\n\n')


def _bytes(m: dict) -> int:
    return int(m["points"].nbytes + 4 * (len(m["verts"]) + len(m["start"]) + len(m["owner"]) + len(m["neighbour"])))


def write_binary(m: dict, folder: Path) -> None:
    """The four lists of a read mesh (cfd_cell_measures.read) into `folder`, as OpenFOAM writes them in binary."""
    note = (f'    note        "nPoints:{len(m["points"])}  nCells:{m["n_cells"]}  nFaces:{len(m["owner"])}  '
            f'nInternalFaces:{len(m["neighbour"])}";\n')

    def put(name: str, cls: str, arrays: list[np.ndarray], note_: str = "") -> None:
        with open(folder / name, "wb") as fh:
            fh.write(_HEAD.format(cls=cls, obj=name, note=note_).encode())
            for a in arrays:
                fh.write(f"{len(a)}\n(".encode())
                np.ascontiguousarray(a).tofile(fh)
                fh.write(b")\n")
    put("points", "vectorField", [m["points"].astype("<f8", copy=False)])
    put("faces", "faceCompactList", [np.append(m["start"], len(m["verts"])).astype("<i4"), m["verts"].astype("<i4", copy=False)])
    put("owner", "labelList", [m["owner"].astype("<i4", copy=False)], note)
    put("neighbour", "labelList", [m["neighbour"].astype("<i4", copy=False)], note)


@contextmanager
def binary_twin(workspace, *, bashrc: str, region: str = "") -> Iterator[Path]:
    """The folder to run the reading tool in. Its sets are in the case's own constant/polyMesh/sets afterwards. A case of
    more than one region, or one on a machine without OpenFOAM (`bashrc`), is read where it is."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.cfd_exports import free_bytes
    ws = Path(workspace)
    pm = ws / "constant" / "polyMesh"
    twin: Path | None = None
    if region or not Path(bashrc).is_file():
        yield ws
        return
    try:
        with CM.read_once():
            c = CM.counts_of(pm)
            # (labels of 32 bits, as the mesh image's OpenFOAM is built; the read and the copy, where a disk may be memory)
            room = c is not None and 2 * CM.working_set(points=c["points"], cells=c["cells"], faces=c["faces"]) < free_bytes()
            m = CM.read_polymesh(pm) if room and not CM._is_binary(pm / "faces") else None
            if m is not None and len(m["verts"]) < (1 << 31) - 1 and _bytes(m) < free_bytes():
                twin = Path(tempfile.mkdtemp(prefix=".binary_", dir=ws))
                to = twin / "constant" / "polyMesh"
                to.mkdir(parents=True)
                (twin / "system").symlink_to((ws / "system").resolve())
                for f in pm.iterdir():
                    if f.name not in _LISTS and f.is_file():        # the boundary, and the zones a mesh may have
                        shutil.copyfile(f, to / f.name)
                write_binary(m, to)
    except (OSError, ValueError, MemoryError):
        logger.warning("the mesh is read as its text: no binary copy of it could be made", exc_info=True)
        if twin is not None:
            shutil.rmtree(twin, ignore_errors=True)
            twin = None
    if twin is None:
        yield ws
        return
    try:
        yield twin
        made = twin / "constant" / "polyMesh" / "sets"
        if made.is_dir():
            (pm / "sets").mkdir(exist_ok=True)
            for f in made.iterdir():
                shutil.move(str(f), str(pm / "sets" / f.name))
    finally:
        shutil.rmtree(twin, ignore_errors=True)


__all__ = ["binary_twin", "write_binary"]
