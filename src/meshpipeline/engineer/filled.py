# Responsibility: THE FILLED MESH OF STRAIGHT TETRAHEDRA, KEPT, SO THAT ONLY THE LAST STEP IS DONE AGAIN: when splitting it
#   into hexahedra or curving it onto the CAD fails, the build stops there with its fill on disk, and after the fix it goes
#   on from that fill; neither the surface nor the fill is made again.
# Owns: what is kept (FILE), putting it back into gmsh node for node, the build a last step's fix goes on from (base_of),
#   Opus's own script on the filled mesh (scripted), and a mesher that died in such a step (died).
# Boundaries: inside a gmsh child, but for base_of and died (the parent). It decides no fix and knows no step: each step has a
#   command of its own (engineer/split_spot, the curving's), which engineer/spot never takes for one of its own.
# Collaborates with: engineer/spot.py (the surface kept the same way), engineer/routes/gmsh_fea.py (the build),
#   sandbox/picture_jail.py (a script runs locked down).
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import spot as SPOT

FILE = "spot_filled.npz"
#: what a stop says when the fill was kept (engineer/spot.Stopped.more; contracts/fix_spot.told lists the stages)
KEPT: dict[str, Any] = {"filled_kept": True, "stages_kept": ["the filled mesh, straight tetrahedra"]}
#: a part's volume in a script's mesh against the fill it was given: a script that lost material is refused
VOLUME_SHARE = 0.03


def _place(gmsh, dim: int, tag: int) -> list[float]:
    """Where an entity is, to know it again; nothing for a volume (its faces say it) or for one gmsh cannot place."""
    try:
        return SPOT._place(gmsh, dim, tag) if dim < 3 else [0.0, 0.0, 0.0]
    except Exception:  # noqa: BLE001 - triangles with no geometry of their own: its number is all there is
        return [0.0, 0.0, 0.0]


def arrays(gmsh) -> dict[str, np.ndarray]:
    """The whole mesh as plain arrays, by the entity each node and element lies on, under its own numbers."""
    ents = [(int(d), int(t)) for d, t in gmsh.model.getEntities()]
    place, start, ustart, tags, xyz, uv, blocks, els, conn, at = [], [0], [0], [], [], [], [], [], [], 0
    n_el = 0
    for i, (d, t) in enumerate(ents):
        place.append(_place(gmsh, d, t))
        nt, nx, nu = gmsh.model.mesh.getNodes(d, t, False, 0 < d < 3)
        nu = nu if 0 < d < 3 else []
        tags.append(np.asarray(nt, dtype=np.int64))
        xyz.append(np.asarray(nx, dtype=float))
        uv.append(np.asarray(nu, dtype=float))
        start.append(start[-1] + len(nt))
        ustart.append(ustart[-1] + len(uv[-1]))
        for kind, el, nodes in zip(*gmsh.model.mesh.getElements(d, t), strict=True):
            blocks.append((i, int(kind), at, at + len(nodes), n_el, n_el + len(el)))
            els.append(np.asarray(el, dtype=np.int64))
            conn.append(np.asarray(nodes, dtype=np.int64))
            at, n_el = at + len(nodes), n_el + len(el)
    none = np.zeros(0, np.int64)
    return {"entities": np.array(ents, dtype=np.int64).reshape(-1, 2), "place": np.array(place, dtype=float).reshape(-1, 3),
            "node_start": np.array(start, dtype=np.int64), "node_tags": np.concatenate(tags or [none]),
            "xyz": np.concatenate(xyz or [np.zeros(0)]), "uv": np.concatenate(uv or [np.zeros(0)]),
            "uv_start": np.array(ustart, dtype=np.int64), "blocks": np.array(blocks, dtype=np.int64).reshape(-1, 6),
            "els": np.concatenate(els or [none]), "conn": np.concatenate(conn or [none])}


def put(gmsh, z: dict[str, np.ndarray]) -> None:
    """The mesh of these arrays in place of the model's."""
    from meshpipeline.engineer.gmsh_prep import MADE
    mesh, xyz, ents = gmsh.model.mesh, z["xyz"].reshape(-1, 3), [tuple(map(int, e)) for e in z["entities"]]
    mesh.clear()
    for i, (d, t) in enumerate(ents):
        a, e = int(z["node_start"][i]), int(z["node_start"][i + 1])
        uv = z["uv"][int(z["uv_start"][i]):int(z["uv_start"][i + 1])]
        if e > a:                       # (a place on the curve or face for every node, or for none: gmsh takes no other)
            mesh.addNodes(d, t, z["node_tags"][a:e], xyz[a:e].ravel(), uv if len(uv) == d * (e - a) else [])
    for i, kind, a, e, x, y in z["blocks"]:
        mesh.addElementsByType(ents[int(i)][1], int(kind), z["els"][int(x):int(y)], z["conn"][int(a):int(e)])
    gmsh.model.setAttribute(MADE, ["1"])        # (its faces hold their mesh: gmsh does not make it again)


class Held:
    """The filled mesh as it stood, in memory: call it to put it back, keep() writes it beside the build."""

    def __init__(self, gmsh) -> None:
        self._gmsh, self.z = gmsh, arrays(gmsh)

    def __call__(self) -> None:
        put(self._gmsh, self.z)

    def keep(self, folder: Path, stage: str = "") -> bool:
        """Never fails the build. `stage`: the step that works on it next, for a mesher that dies in it (died)."""
        try:
            tmp = Path(folder) / f"{FILE}.part"
            with open(tmp, "wb") as fh:
                np.savez(fh, stage=np.array(stage), **self.z)
            tmp.replace(Path(folder) / FILE)
            return True
        except Exception as exc:  # noqa: BLE001 - then a fix starts from the part instead, and the stop says nothing is kept
            print(f"filled: the filled mesh was not kept ({type(exc).__name__}: {exc})")
            return False


def hold(gmsh) -> Held:
    return Held(gmsh)


def keep(gmsh, folder: Path, stage: str = "") -> bool:
    """The filled mesh as it stands, beside the build."""
    try:
        return hold(gmsh).keep(folder, stage)
    except Exception as exc:  # noqa: BLE001 - as Held.keep
        print(f"filled: the filled mesh was not kept ({type(exc).__name__}: {exc})")
        return False


def forget(folder: Path) -> None:
    """The step it was kept for went well."""
    (Path(folder) / FILE).unlink(missing_ok=True)


def kept(folder: Path) -> bool:
    return (Path(folder) / FILE).is_file()


def restore(gmsh, folder: Path) -> bool:
    """The kept fill put back on the part read again, node for node; False (nothing changed) when there is none or an entity
    stands elsewhere now."""
    if not kept(folder):
        return False
    with np.load(Path(folder) / FILE, allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    now = [(int(d), int(t)) for d, t in gmsh.model.getEntities()]
    if [tuple(map(int, e)) for e in z["entities"]] != now:
        return False
    diag = float(np.linalg.norm(np.ptp(z["xyz"].reshape(-1, 3), axis=0))) or 1.0
    here = np.array([_place(gmsh, d, t) for d, t in now]).reshape(-1, 3)
    if np.abs(here - z["place"]).max(initial=0.0) > SPOT.SAME * diag:
        return False
    put(gmsh, z)
    from meshpipeline.engineer import surface_tips as TIPS
    TIPS.measure(gmsh)                  # (a fact of the surface that came back: told by the build that goes on, too)
    return True


def rows(base: Path, controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What each of these commands did to the mesh kept in `base`, as that build measured it: the build that goes on says it."""
    try:
        was = {r.get("id"): r for r in json.loads((Path(base) / "result.json").read_text(encoding="utf-8")).get("applied") or []}
    except (OSError, ValueError):
        was = {}
    return [{"id": c.get("id"), "op": c.get("op"), "done": True, **was.get(c.get("id"), {}), "note": "; ".join(filter(None, [
        str((was.get(c.get("id")) or {}).get("note") or ""), f"in the mesh kept from {Path(base).name}"]))} for c in controls]


def of(controls: list[dict[str, Any]] | None, op: str) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == op]


def base_of(run_dir: Path, controls: list[dict[str, Any]], op: str) -> Path | None:
    """The stopped build whose fill this one goes on from: the last `op` command's base, when nothing but that command was
    added since. None: the build starts anew, with every `op` command carried out when it comes to that step."""
    fixes = of(controls, op)
    if not fixes or not fixes[-1].get("base"):
        return None
    folder = Path(run_dir) / "builds" / str(fixes[-1]["base"])
    try:
        was = json.loads((folder / "job.json").read_text(encoding="utf-8")).get("controls") or []
    except (OSError, ValueError):
        return None
    same = SPOT._plain(was) == SPOT._plain([c for c in controls if c is not fixes[-1]])
    return folder if same and kept(folder) else None


def died(folder: Path, why: str, *, quiet: bool = False) -> SPOT.Stopped | None:
    """The stop of a mesher that crashed or hung in a step on the kept fill; None when no fill was kept for one, so it was an
    earlier step."""
    if not kept(folder):
        return None
    try:
        with np.load(Path(folder) / FILE, allow_pickle=False) as f:
            stage = str(f["stage"])
    except (OSError, ValueError, KeyError):
        return None
    if not stage:
        return None
    word = "went quiet" if quiet else "stopped"
    return SPOT.Stopped(f"the mesher {word} in the step \"{stage}\", on the filled mesh: {why}", [], [], [],
                        kind="quiet" if quiet else "crash", more={"stage": stage, **KEPT})


def _volumes(gmsh) -> dict[int, float]:
    """What each part's elements hold, mm3."""
    out: dict[int, float] = {}
    for _d, t in gmsh.model.getEntities(3):
        out[t] = 0.0
        for kind in gmsh.model.mesh.getElementTypes(3, t):
            el, _n = gmsh.model.mesh.getElementsByType(kind, t)
            if len(el):
                out[t] += float(np.abs(gmsh.model.mesh.getElementQualities(el, "volume")).sum())
    return out


def scripted(gmsh, code: str, *, cores: int = 1, places: list[list[float]] | None = None) -> str:
    """Opus's own script on the filled mesh in the model: it runs locked down with gmsh open on the part and that whole mesh on
    it, and the mesh it leaves takes its place. What it printed; raises with why (the caller puts the held mesh back), for one
    that left the mesh as it was sandbox/picture_jail.Looked."""
    from meshpipeline.engineer.gmsh_prep import from_triangles
    from meshpipeline.sandbox import picture_jail as JAIL
    was = _volumes(gmsh)
    with tempfile.TemporaryDirectory(prefix="gmsh_filled_") as d:
        part, fill, got = Path(d) / "part.brep", Path(d) / "filled.npz", Path(d) / "mesh.npz"
        if not from_triangles(gmsh):
            gmsh.write(str(part))
        skins = [(v, abs(int(f))) for _d, v in gmsh.model.getEntities(3) for _e, f in gmsh.model.getBoundary([(3, v)], False, False)]
        np.savez(fill, places=np.array(places or [], dtype=float).reshape(-1, 3),
                 skins=np.array(skins, dtype=np.int64).reshape(-1, 2), **arrays(gmsh))
        run = JAIL.run_filled(code, fill.read_bytes(), got, part=part.read_bytes() if part.is_file() else None, cores=cores)
        if run.printed:
            print(run.printed)
        printed = f"; {said}" if (said := run.print_out()) else ""
        if not run.ok:
            raise run.refused()
        with np.load(got, allow_pickle=False) as f:
            z = {k: f[k] for k in f.files}
    if not np.isfinite(z["xyz"]).all():
        raise RuntimeError(f"the script's mesh holds points that are not numbers{printed}")
    lost = np.setdiff1d(z["conn"], z["node_tags"])
    if len(lost):
        raise RuntimeError(f"{len(lost)} node(s) of the script's elements lie on no point, edge, face or part of this part: "
                           f"entities the script added are not taken back{printed}")
    put(gmsh, z)
    now = _volumes(gmsh)
    for t, v in was.items():
        if abs(now[t] - v) > VOLUME_SHARE * v:
            raise RuntimeError(f"the script's mesh of P{t} holds {now[t]:.6g} mm3 where the fill held {v:.6g} mm3{printed}")
    return printed


__all__ = ["FILE", "KEPT", "Held", "arrays", "base_of", "died", "forget", "hold", "keep", "kept", "of", "put", "restore", "rows", "scripted"]
