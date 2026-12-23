# Responsibility: THE MESH FILE READ BACK, right after the step that wrote it (the pipeline's step 6: "nothing written" is a
#   failure like any other). 22 Dec, a forced one: the file came out with 0 bytes, every number beside it was good, Opus said
#   "good to go", and the run ended red at its delivery.
# Owns: what a build's files have to hold (counted from the model by the program that wrote them), and what is missing of it.
# Boundaries: it reads and counts; it never writes a mesh and never decides. A file that is not whole is a stop (engineer/spot).
# Collaborates with: engineer/routes/gmsh_fea.py and plane_fea.py (both sides), engines/gmsh/msh_file.py.
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np


def counted(gmsh, dim: int = 3) -> dict[str, Any]:
    """What the file just written has to hold: the elements of every body (every face, for a 2D model), from the model."""
    return {"dim": dim, "each": {str(int(t)): n for _d, t in gmsh.model.getEntities(dim)
                                 if (n := sum(len(e) for e in gmsh.model.mesh.getElements(dim, t)[1]))}}


def held(path: Path, dim: int) -> dict[str, int]:
    """The elements of every body in a mesh file (MSH 4.1, binary or text); ValueError when it is not whole."""
    from meshpipeline.engines.gmsh.msh_file import MshFile
    with open(path, "rb") as fh:
        first, form = fh.readline(), fh.readline().split()[:2]
        if first.strip() != b"$MeshFormat":
            raise ValueError("it does not begin as a mesh file")
        out: dict[str, int] = {}
        if form == [b"4.1", b"0"]:
            for line in fh:
                if line.startswith(b"$Elements"):
                    break
            else:
                raise ValueError("it ends before its elements")
            for _ in range(int(fh.readline().split()[0])):
                d, ent, _kind, n = (int(v) for v in fh.readline().split())
                if d == dim:
                    out[str(ent)] = out.get(str(ent), 0) + n
                for _row in range(n):
                    if not fh.readline().strip():
                        raise ValueError("it ends in the middle of its elements")
            if not fh.readline().startswith(b"$EndElements"):
                raise ValueError("it ends in the middle of its elements")
            return out
    for b in MshFile.read(path).elements:
        if b.dim == dim:
            out[str(b.ent)] = out.get(str(b.ent), 0) + len(b.rows)
    return out


def missing(folder: Path, res: dict[str, Any]) -> tuple[str, list[int]]:
    """(what is wrong with the files of a build that says it made a mesh, the bodies missing); ("", []) when they are whole.
    `res`: the build's own result.json."""
    path, want = Path(str(res.get("mesh_path") or folder / "mesh.msh")), res.get("in_file") or {}
    dim, each = int(want.get("dim") or 3), dict(want.get("each") or {})
    made = sum(each.values()) or int(res.get("elements") or 0)
    try:
        got = held(path, dim)
    except (OSError, ValueError, IndexError) as exc:
        size = path.stat().st_size if path.exists() else None
        what = "is not there" if size is None else "is empty (0 bytes)" if not size else f"is not whole: {exc} ({size:,} bytes)"
        return f"the mesh was made ({made:,} elements), but its file {path.name} {what}", []
    gone = sorted(int(t) for t in each if not got.get(t))
    if gone:
        return (f"the mesh was made ({made:,} elements), but its file {path.name} has no elements of "
                + ", ".join(f"P{t}" for t in gone[:8]) + (f" and {len(gone) - 8} more" if len(gone) > 8 else ""), gone)
    if sum(got.values()) != made:
        return f"the mesh was made ({made:,} elements), but its file {path.name} holds {sum(got.values()):,}", []
    for key, read in (("facts_path", _json), ("arrays_path", _npz)):
        name = res.get(key)
        try:
            if not name or not read(Path(str(name))):
                raise ValueError("it holds nothing")
        except Exception as exc:  # noqa: BLE001 - whatever is wrong with it: Opus would judge a mesh with no measures
            return f"the mesh was made and written ({made:,} elements), but {Path(str(name or key)).name}, its measures, cannot be read: {exc}", []
    return "", []


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _npz(path: Path) -> int:
    with np.load(path, allow_pickle=False) as z:
        return sum(z[k].size for k in z.files)
