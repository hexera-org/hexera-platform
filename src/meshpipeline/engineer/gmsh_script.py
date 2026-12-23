# Responsibility: OPUS'S OWN GMSH SCRIPT, THE LAST RESORT (Areen, 21 Dec: "yes build both"): when a build failed and no
#   setting reaches the failure, Opus writes the meshing steps for this one part; they run locked down and the mesh
#   they make comes back onto the part, where it meets every check a build of ours meets.
# Owns: what the script is given (the part in millimetres as the build prepared it, the build's cores), and putting its
#   mesh on the build's own model: each of its volumes, faces and edges matched to ours by place and size.
# Boundaries: the script never runs in this process, only in the jail (sandbox/picture_jail.run_mesh: no network, no
#   secrets, one folder to write); what it hands back is numbers, read as numbers. A mesh that lost a part, or whose
#   volume is not the part's, is refused with why.
# Collaborates with: engineer/routes/gmsh_fea.py (the build), sandbox/picture_jail.py, sandbox/picture_child.py.
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

import numpy as np

OP = "script"
#: the build waits for a script this long before it is judged stuck (the jail stops it first)
WALL_S = 3900.0
#: a volume, face or edge is the same one when its middle is this close (of the part's size) and its size this alike
PLACE, SIZE = 1e-4, 2e-3
#: the mesh's volume against the CAD's, part by part: straight elements on a curved wall lose a little
VOLUME_SHARE = 0.03
#: gmsh's linear element types and their nodes
NODES = {15: 1, 1: 2, 2: 3, 3: 4, 4: 4, 5: 8, 6: 6, 7: 5}


def of(controls: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((c for c in reversed(controls or []) if c.get("op") == OP), None)


def mesh(gmsh, code: str, *, cores: int) -> str:
    """Run the script on the model as it stands and put its mesh on it (on a part with no CAD solid: the mesh is the part,
    engineer/script_part). What it came to and what the script printed; raises with why."""
    from meshpipeline.engineer import script_part as PART
    from meshpipeline.engineer.gmsh_prep import from_triangles
    from meshpipeline.sandbox import picture_jail as JAIL

    faces, solids = PART.drawn(gmsh) if PART.needed(gmsh) else ({}, {})

    with tempfile.TemporaryDirectory(prefix="gmsh_script_") as d:
        part, got = Path(d) / "part.brep", Path(d) / "mesh.npz"
        if from_triangles(gmsh):
            np.savez(part.with_suffix(".npz"), **PART.given(faces, solids))
            run = JAIL.run_mesh(code, None, got, cores=cores, triangles=part.with_suffix(".npz").read_bytes())
        else:
            gmsh.write(str(part))
            run = JAIL.run_mesh(code, part.read_bytes(), got, cores=cores)
        if run.printed:
            print(run.printed)
        if not run.ok:
            raise RuntimeError(f"the script stopped: {run.error}"
                               + (f"; it had printed: {run.printed.strip()[-600:]}" if run.printed.strip() else ""))
        with np.load(got, allow_pickle=False) as z:
            data = {k: z[k] for k in z.files}
    printed = f"; it printed: {run.printed.strip()[-600:]}" if run.printed.strip() else ""
    try:
        said = PART.put(gmsh, data, faces, solids) if faces else put(gmsh, data)
    except RuntimeError as exc:
        raise RuntimeError(f"{exc}{printed}") from exc
    return "; ".join(["meshed by the script", *([said] if said else [])]) + printed


def _ours(gmsh) -> dict[int, list[tuple[int, float, np.ndarray]]]:
    out: dict[int, list[tuple[int, float, np.ndarray]]] = {}
    for dim in range(4):
        rows = []
        for _d, t in gmsh.model.getEntities(dim):
            if dim == 0:
                rows.append((t, 0.0, np.array(gmsh.model.getValue(0, t, []))))
            else:
                rows.append((t, float(gmsh.model.occ.getMass(dim, t)),
                             np.array(gmsh.model.occ.getCenterOfMass(dim, t))))
        out[dim] = rows
    return out


def match(ours: list[tuple[int, float, np.ndarray]], place: np.ndarray, size: float, diag: float,
          taken: set[int]) -> int | None:
    """Our entity that stands where this one stands, or None."""
    best, best_d = None, PLACE * diag
    for t, s, c in ours:
        if t in taken or abs(s - size) > SIZE * max(abs(s), abs(size)) + 1e-12:
            continue
        far = float(np.linalg.norm(c - place))
        if far <= best_d:
            best, best_d = t, far
    return best


def put(gmsh, z: dict[str, np.ndarray]) -> None:
    """The script's mesh onto this model: nodes and elements by the entity they lie on. A face or edge the script
    changed goes to the nearest of ours of its kind that nothing else took; a lost or added part is refused."""
    x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(-1, -1)
    diag = float(np.linalg.norm([x1 - x0, y1 - y0, z1 - z0])) or 1.0
    ours = _ours(gmsh)
    ents, place, size = z["entities"].reshape(-1, 2), z["place"].reshape(-1, 3), z["size"].reshape(-1)
    if not np.isfinite(z["xyz"]).all():
        raise RuntimeError("the script's mesh holds points that are not numbers")
    to: dict[int, int] = {}
    left: list[int] = []
    taken: dict[int, set[int]] = {d: set() for d in range(4)}
    for i, (dim, _t) in enumerate(ents):
        t = match(ours[int(dim)], place[i], float(size[i]), diag, taken[int(dim)])
        if t is None:
            left.append(i)
        else:
            to[i] = t
            taken[int(dim)].add(t)
    lost = [t for t, _s, _c in ours[3] if t not in taken[3]]
    if lost or any(int(ents[i][0]) == 3 for i in left):
        raise RuntimeError("the script changed the part: " + (", ".join(f"P{t}" for t in lost) or "a body was added")
                           + " no longer stands where the CAD has it")
    for i in left:
        dim = int(ents[i][0])
        rows = [r for r in ours[dim] if r[0] not in taken[dim]] or ours[dim]
        if not rows:
            raise RuntimeError("the script's mesh has a face or edge the part has none of")
        to[i] = min(rows, key=lambda r: float(np.linalg.norm(r[2] - place[i])))[0]
    gmsh.model.mesh.clear()
    n_at, tags, xyz = z["node_start"], z["node_tags"].astype(np.uint64), z["xyz"].reshape(-1, 3)
    for i, (dim, _t) in enumerate(ents):
        a, b = int(n_at[i]), int(n_at[i + 1])
        if b > a:
            gmsh.model.mesh.addNodes(int(dim), to[i], tags[a:b], xyz[a:b].ravel())
    next_tag = 1
    for row, (i, kind, a, b) in enumerate(z["blocks"].reshape(-1, 4)):
        kind = int(kind)
        if kind not in NODES:
            raise RuntimeError(f"the script made elements of gmsh type {kind}: only linear ones are taken (row {row})")
        conn = z["conn"][int(a):int(b)].astype(np.uint64)
        n = len(conn) // NODES[kind]
        gmsh.model.mesh.addElements(int(ents[int(i)][0]), to[int(i)], [kind],
                                    [np.arange(next_tag, next_tag + n, dtype=np.uint64)], [conn])
        next_tag += n
    for t, cad, _c in ours[3]:
        made = 0.0
        for kind in gmsh.model.mesh.getElementTypes(3, t):
            el, _n = gmsh.model.mesh.getElementsByType(kind, t)
            made += float(np.abs(gmsh.model.mesh.getElementQualities(el, "volume")).sum()) if len(el) else 0.0
        if abs(made - cad) > VOLUME_SHARE * abs(cad):
            raise RuntimeError(f"the script's mesh of P{t} holds {made:.6g} mm3 where the CAD holds {cad:.6g} mm3")
