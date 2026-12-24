# Responsibility: OPUS'S SCRIPT FOR SOME FACES RUN AT THE STOP, BEFORE ANY BUILD (Areen, 22 Dec: a script that is not through costs
#   seconds): the part and the surface mesh the stopped build kept are opened again in a program of their own, and the script goes
#   through the very steps the build takes it through (engineer/spot.scripted).
# Owns: that program and what comes back of it. Boundaries: it changes nothing of the stopped build; a surface that does not open
#   as it was kept is no refusal: the next build then runs the script.
# Collaborates with: engineer/spot.py (a FEA surface), engineer/cfd_wall.py (a flow part's wall), engineer/session.py (_script_first).
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np


def tried(folder: Path, fix: dict[str, Any], *, cores: int, wall: bool = False) -> dict[str, Any] | None:
    """{said, surface, at} of a script that is through; raises Refused with why and what it had made; None when the kept surface
    could not be opened again."""
    from meshpipeline.engineer.routes.base import run_child
    from meshpipeline.sandbox import picture_jail as JAIL
    with tempfile.TemporaryDirectory(prefix="script_faces_") as d:
        out = Path(d)
        (out / "ask.json").write_text(json.dumps({"folder": str(folder), "fix": fix, "cores": cores, "wall": wall}), encoding="utf-8")
        rc, _s, tail = run_child("meshpipeline.engineer.script_faces", [d], log=out / "try.log", watch=out)
        if not (out / "got.json").is_file():
            raise JAIL.Refused(f"{JAIL.NOT_JUDGED}the program it is tried in ended ({rc}): {tail.strip()[-600:]}", ours=True)
        got = json.loads((out / "got.json").read_text(encoding="utf-8"))
        surface = None
        if (out / "made.npz").is_file():
            with np.load(out / "made.npz", allow_pickle=False) as z:
                surface = (z["P"], z["T"])
    if got.get("closed"):
        return None
    if "why" in got:
        raise (JAIL.Looked if got["looked"] else JAIL.Refused)(got["why"], got["at"], surface, got["ours"])
    return {"said": got["said"], "surface": surface, "at": []}


def _opened(gmsh, folder: Path) -> dict[tuple[int, int], int] | None:
    """The surface the stopped build kept, put back on the kept part, which numbers its entities anew when it is read again: {(dimension,
    number here): the number that build and its stop call it by}. None when something does not stand where it stood."""
    from meshpipeline.engineer import spot as SPOT
    from meshpipeline.engineer.gmsh_prep import MADE
    from meshpipeline.engineer.gmsh_script import WHOLE
    from meshpipeline.sandbox.picture_lib.script_room import Tags
    with np.load(folder / WHOLE, allow_pickle=False) as f:
        if "entities" not in f.files:
            return None
        tags = Tags(gmsh, f["entities"], f["place"])
    tags.known()
    with np.load(folder / SPOT.SURFACE, allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    to = {("VEFP".index(k[0]), int(k[1:])): n for k, n in tags.items()}
    now = [(int(d), to.get((int(d), int(t)))) for d, t in z["entities"]]
    diag = float(np.linalg.norm(np.ptp(z["xyz"].reshape(-1, 3), axis=0))) or 1.0
    if any(t is None for _d, t in now) or np.abs(np.array([SPOT._place(gmsh, d, int(t or 0)) for d, t in now]) - z["place"]).max(initial=0.0) > SPOT.SAME * diag:
        return None
    gmsh.model.mesh.clear()
    SPOT._put(gmsh, z, [(d, int(t or 0)) for d, t in now], (0, 1, 2))
    gmsh.model.setAttribute(MADE, ["1"])
    return {(d, n): t for (d, t), n in to.items()}


def _made(gmsh) -> tuple[np.ndarray, np.ndarray]:
    """The surface mesh as it stands in gmsh, in triangles."""
    tags, xyz, _uv = gmsh.model.mesh.getNodes()
    order = np.argsort(tags)
    rows = []
    for kind, on in zip(*[gmsh.model.mesh.getElements(2)[i] for i in (0, 2)], strict=True):
        n = np.asarray(on, dtype=np.int64).reshape(-1, gmsh.model.mesh.getElementProperties(int(kind))[3])
        corners = n[:, :gmsh.model.mesh.getElementProperties(int(kind))[5]]
        rows += [corners[:, [0, i, i + 1]] for i in range(1, corners.shape[1] - 1)]
    T = np.concatenate(rows) if rows else np.zeros((0, 3), dtype=np.int64)
    return np.asarray(xyz).reshape(-1, 3)[order], np.searchsorted(tags[order], T)


def main(argv: list[str]) -> int:
    import gmsh

    from meshpipeline.engineer import cfd_wall as CW
    from meshpipeline.engineer import spot as SPOT
    from meshpipeline.engineer.gmsh_script import PART
    from meshpipeline.engines.bodyfit import wall_spot as WS
    from meshpipeline.sandbox.picture_jail import Refused
    out = Path(argv[0])
    ask = json.loads((out / "ask.json").read_text(encoding="utf-8"))
    folder, fix, code = Path(ask["folder"]), ask["fix"], str(ask["fix"].get("code") or "")
    got: dict[str, Any] = {}
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 1)
        gmsh.option.setNumber("General.NumThreads", int(ask["cores"]))
        case = folder / "case"
        gmsh.model.occ.importShapes(str(case / WS.JOINED if ask["wall"] else folder / PART))
        gmsh.model.occ.synchronize()
        names = ({} if WS.restore(gmsh, case) else None) if ask["wall"] else _opened(gmsh, folder)
        if names is None:
            got = {"closed": True}
        else:
            stop = (CW if ask["wall"] else SPOT).read(folder)
            faces = (WS.named(gmsh, {"faces": fix["faces"], "pts_mm": CW._points(folder.parents[1] / "scene" / "scene.npz", fix["faces"])})
                     if ask["wall"] else [n for (d, n), t in names.items() if d == 2 and t in SPOT.tags_of(fix["faces"])])
            try:
                got = {"said": SPOT.scripted(gmsh, faces, code, int(ask["cores"]), stop, names)}
                surface: Any = _made(gmsh)
            except RuntimeError as exc:
                got = {"why": str(exc), **{k: getattr(exc, k, v) for k, v in (("at", []), ("ours", False), ("looked", False))}}
                surface = exc.surface if isinstance(exc, Refused) else None
            if surface is not None:
                np.savez(out / "made.npz", P=surface[0], T=surface[1])
    finally:
        gmsh.finalize()
    (out / "got.part").write_text(json.dumps(got, default=float), encoding="utf-8")
    (out / "got.part").replace(out / "got.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
