# Responsibility: AN ASSEMBLY'S gmsh FILES (mesh.msh, and mesh.unv when asked) from the same prepared mesh its solver files are written from: every part its own volume, each side of a joint on its own nodes where the parts are not one mesh, and the parts, faces, joint sides and named groups by the names the solver files give them; and reading such a file back as one surface per CAD face.
# Boundaries: it writes and reads; the joints are engines/fea_engineer_joints', the numbering engines/fea_assembly_deck.prepare's. gmsh's formats hold no contact or tie: they hold the two sides, named.
# Collaborates with: engines/fea_engineer_joints.py (write), engines/fea_assembly_deck.py (Prepared, named_groups), engines/fea_engineer.py (the .unv names code_aster cuts), engines/gmsh/viewer_surface.py and engines/mark_measure.py (second_sides).
"""THE SAME MESH SAYS THE SAME THING IN EVERY FORMAT (live, 22 Dec 2026, two bolted plates: four contact pairs). mesh.inp,
.bdf and .cdb were written from the parts pulled apart at their contacts, mesh.msh and mesh.unv before that, from the one mesh
the parts are built as: opened in gmsh, Salome or code_aster the plates were welded. All of them are now written from one
prepared mesh, with the same node and element numbers.

A surface in the file is a CAD face as one part has it: Part_k_Face_j. Its number is the CAD face's own (j) for the first part
that has it; the second side of a contact or a tie, on its own nodes in the same place, takes a number after the last face's."""
from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np

_FACE = re.compile(r"^Part_(\d+)_Face_(\d+)$")
#: a joint's side in mesh.unv: code_aster reads a group's name to 8 characters (engines/fea_engineer.ASTER_NAME_CHARS)
_SIDE = re.compile(r"^(Bond|Tie|Contact)_(\d+)_Part_(\d+)$")


def _keys(fs: Any) -> np.ndarray:
    return np.asarray(fs.elements, np.int64) * 8 + np.asarray(fs.labels, np.int64)


def _surfaces(prep: Any, loose: Mapping[int, np.ndarray]) -> tuple[list[tuple[int, np.ndarray]], dict[str, list[int]]]:
    """([(surface number, its triangles' nodes in gmsh's order)], {name: surface numbers}): the parts' faces, the joints'
    sides, and `loose` (faces no part's name covers, by number), each triangle once."""
    from meshpipeline.engines.fea_assembly_deck import _face_set
    from meshpipeline.engines.gmsh.abaqus_deck import TET10_FACE_NODES, TET_FACE_CORNERS

    el = np.asarray(prep.elements, np.int64)
    table = np.asarray(TET10_FACE_NODES if el.shape[1] == 10 else TET_FACE_CORNERS)

    def triangles(fs: Any) -> np.ndarray:
        return el[np.asarray(fs.elements)[:, None] - 1, table[np.asarray(fs.labels) - 1]]

    of = {f.name: _FACE.match(f.name) for f in prep.faces}
    spare = max([int(m.group(2)) for m in of.values() if m] + [int(t) for t in loose] + [0]) + 1
    out: list[tuple[int, np.ndarray]] = []
    names: dict[str, list[int]] = {}
    seen: dict[int, list[tuple[np.ndarray, int]]] = {}
    where: list[tuple[int, int]] = []                       # (one of its element faces, its surface), face by face
    for fs in prep.faces:
        m = of[fs.name]
        tri = triangles(fs)
        same = np.sort(np.sort(tri[:, :3], axis=1), axis=0)
        got = seen.setdefault(int(m.group(2)), []) if m else []
        tag = next((t for rows, t in got if rows.shape == same.shape and np.array_equal(rows, same)), None)
        if tag is None:
            tag = int(m.group(2)) if m and not got else spare
            spare += tag == spare
            out.append((tag, tri))
            got.append((same, tag))
        names[fs.name] = [tag]
        where.append((int(_keys(fs)[0]), tag))
    at, tags = np.array([w[0] for w in where], np.int64), np.array([w[1] for w in where], np.int64)
    for j in prep.joints:
        for side in j.sides:
            names[side.name] = sorted(set(tags[np.isin(at, _keys(side))].tolist()))
    for t, rows in loose.items():
        fs = _face_set("", el, np.asarray(rows, np.int64)[:, :3], np.ones(len(el), bool))
        if fs is not None:
            out.append((int(t), triangles(fs)))
    return out, {n: v for n, v in names.items() if v}


def _short(name: str) -> str:
    m = _SIDE.match(name)
    return f"{m.group(1)[0]}{m.group(2)}_P{m.group(3)}" if m else name


def write(path: Path | str, prep: Any, *, groups: dict | None = None, loose: Mapping[int, np.ndarray] | None = None,
          unv: Path | str | None = None) -> dict[str, Any]:
    """The prepared assembly (fea_assembly_deck.Prepared) as gmsh's .msh, and as .unv at `unv` too when given. The groups:
    all solids ("solid") and the whole boundary ("free") as every solid mesh has them, then Part_k, Part_k_Face_j, each
    joint's two sides, and the named groups. In the .unv the joints' sides have short names (C1_P2: Contact_1_Part_2) and
    the faces none (code_aster would cut hundreds of them to one name). Returns {"nodes", "elements", "names", and for the
    .unv "sides"}."""
    import gmsh

    from meshpipeline.engines.fea_assembly_deck import named_groups
    from meshpipeline.engines.gmsh.abaqus_deck import GMSH_TET10_TO_SOLVER

    surfaces, names = _surfaces(prep, loose or {})
    faces, parts = named_groups(prep, groups)
    for name, fs in faces.items():
        hit = {n for g in ((groups or {}).get(name) or {}).get("faces") or [] for n in names.get(str(g), [])}
        names[name] = sorted(hit) if fs is not None else []
    el = np.asarray(prep.elements, np.int64)
    ten = el.shape[1] == 10
    conn = el[:, np.argsort(np.asarray(GMSH_TET10_TO_SOLVER))] if ten else el
    ids, xyz = np.asarray(prep.node_ids, np.int64), np.asarray(prep.xyz, float)
    row = np.full(int(ids.max()) + 1, -1, np.int64)
    row[ids] = np.arange(len(ids))
    mine = not gmsh.isInitialized()
    if mine:
        gmsh.initialize(["-noenv"], interruptible=False)
    before = gmsh.model.getCurrent() if gmsh.model.list() else None
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add(f"assembly_{id(prep)}")
        for tag, _t in surfaces:
            gmsh.model.addDiscreteEntity(2, tag)
        bounds: dict[int, list[int]] = {}
        for name, tags in names.items():
            m = _FACE.match(name)
            if m:
                bounds.setdefault(int(m.group(1)), []).extend(tags)
        placed = np.zeros(len(ids), bool)
        for p in prep.parts:
            n = int(p["n"])
            gmsh.model.addDiscreteEntity(3, n, sorted(set(bounds.get(n) or [])))
            its = conn[int(p["first"]) - 1:int(p["last"])]
            here = np.zeros(len(ids), bool)
            here[row[its.ravel()]] = True
            here &= ~placed                                  # (parts that are one mesh share theirs: with the first)
            placed |= here
            gmsh.model.mesh.addNodes(3, n, ids[here].tolist(), xyz[here].ravel().tolist())
        for p in prep.parts:
            first, last = int(p["first"]), int(p["last"])
            gmsh.model.mesh.addElementsByType(int(p["n"]), 11 if ten else 4, np.arange(first, last + 1), conn[first - 1:last].ravel())
        at = len(el) + 1
        for tag, tri in surfaces:
            gmsh.model.mesh.addElementsByType(tag, 9 if ten else 2, np.arange(at, at + len(tri)), tri.ravel())
            at += len(tri)
        solids = [int(p["n"]) for p in prep.parts]
        gmsh.model.addPhysicalGroup(3, solids, name="solid")
        gmsh.model.addPhysicalGroup(2, sorted(t for t, _x in surfaces), name="free")
        for n in solids:
            gmsh.model.addPhysicalGroup(3, [n], name=f"Part_{n}")
        for name, nums in parts.items():
            gmsh.model.addPhysicalGroup(3, nums, name=name)
        sides = [s.name for j in prep.joints for s in j.sides if s.name in names]
        gmsh.option.setNumber("Mesh.SaveAll", 0)
        out: dict[str, Any] = {"nodes": int(len(ids)), "elements": int(len(el)),
                               "names": [*(f"Part_{n}" for n in solids), *names, *parts]}
        if unv is not None:
            for name in sides:
                gmsh.model.addPhysicalGroup(2, names[name], name=_short(name))
            named = [gmsh.model.addPhysicalGroup(2, names[g], name=g) for g in faces if names.get(g)]
            gmsh.option.setNumber("Mesh.SaveGroupsOfNodes", 1)
            gmsh.write(str(unv))
            gmsh.option.setNumber("Mesh.SaveGroupsOfNodes", 0)
            out["sides"] = {_short(s): s for s in sides}
            short = set(out["sides"])
            gmsh.model.removePhysicalGroups([(2, t) for _d, t in gmsh.model.getPhysicalGroups(2)
                                             if t in named or gmsh.model.getPhysicalName(2, t) in short])
        for name, tags in names.items():
            gmsh.model.addPhysicalGroup(2, tags, name=name)
        gmsh.write(str(path))
    finally:
        gmsh.model.remove()
        if mine:
            gmsh.finalize()
        elif before is not None and before in gmsh.model.list():
            gmsh.model.setCurrent(before)
    return out


def second_sides(gmsh: Any) -> set[int]:
    """The surfaces of the open .msh that lie where another part's side of the same CAD face is already in it (a contact or
    a tie has two): left out of a view and of a face's measures, which take each CAD face once."""
    have = {int(t) for _d, t in gmsh.model.getEntities(2)}
    out: set[int] = set()
    for _d, g in gmsh.model.getPhysicalGroups(2):
        m = _FACE.match(str(gmsh.model.getPhysicalName(2, g) or ""))
        if m and int(m.group(2)) in have:
            out |= {int(t) for t in gmsh.model.getEntitiesForPhysicalGroup(2, g) if int(t) != int(m.group(2))}
    return out


__all__ = ["second_sides", "write"]
