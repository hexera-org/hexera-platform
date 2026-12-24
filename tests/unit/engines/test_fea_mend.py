# Responsibility: Verify LAD-fea-19 (engines/fea_mend.py): a mesh valid but for a few flat or inside-out tetrahedra is mended where they are - its surface untouched, every element valid after - and a mesh with them everywhere is left for a new pass; the ladder's pass record says what was mended and why a pass was retried.
# Boundaries: gmsh meshes of small boxes made here; no CAD file, no fTetWild binary, no driver run.
from __future__ import annotations

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engines import fea_mend as M  # noqa: E402


@pytest.fixture()
def model():
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("mend_test")
    occ = gmsh.model.occ
    skin = occ.addBox(0, 0, 0, 0.03, 0.03, 0.004)
    ribs = [occ.addBox(0.01 * i - 0.001, 0, 0.004, 0.002, 0.03, 0.006) for i in (1, 2)]
    occ.fuse([(3, skin)], [(3, r) for r in ribs])
    occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 0.001)
    gmsh.model.mesh.generate(3)
    yield gmsh
    gmsh.finalize()


def _arrays(g):
    tags, xyz, _ = g.model.mesh.getNodes()
    xyz = np.asarray(xyz).reshape(-1, 3)
    idx = np.zeros(int(tags.max()) + 1, dtype=np.int64)
    idx[tags] = np.arange(len(tags))
    etags, nodes = g.model.mesh.getElementsByType(4)
    return xyz, idx[np.asarray(nodes).reshape(-1, 4)], etags


def _flatten(xyz, tets, k, seed=0):
    """`k` inside nodes moved onto (or past) the plane of a face of one of their elements: flat and inside-out ones."""
    rng = np.random.default_rng(seed)
    bnd = np.zeros(len(xyz), bool)
    bnd[np.unique(M._boundary_faces(tets))] = True
    ptr, owner = M._node_tets(tets, len(xyz))
    xyz = xyz.copy()
    for v in rng.choice(np.flatnonzero(~bnd), k, replace=False):
        t = tets[owner[ptr[v]]]
        f = t[M._FACES[int(np.flatnonzero(t == v)[0])]]
        a, b, c = xyz[f]
        n = np.cross(b - a, c - a)
        n /= np.linalg.norm(n)
        xyz[v] -= n * float(np.dot(xyz[v] - a, n)) * (1.0 + rng.choice([0.0, 0.2]))
    return xyz, bnd


def test_the_measure_is_gmshs_own_sicn(model):
    xyz, tets, etags = _arrays(model)
    gq = np.asarray(model.model.mesh.getElementQualities(list(etags), "minSICN"))
    assert np.abs(M.sicn(xyz, tets) - gq).max() < 1e-9


@pytest.mark.parametrize("locked", [False, True])
def test_a_few_flat_elements_are_mended_in_place_and_the_surface_is_untouched(model, locked):
    xyz, tets, _ = _arrays(model)
    bad_xyz, bnd = _flatten(xyz, tets, 12)
    assert (M.sicn(bad_xyz, tets) <= M.FLOOR).sum() > 12
    # locked everywhere: no node may move, so only the local re-mesh can mend
    x2, t2, rec = M.mend(bad_xyz, tets, gmsh=model, locked=np.ones(len(xyz), bool) if locked else None)
    assert rec["mended"] == rec["elements"] and rec["left"] == 0 and not rec.get("widespread")
    assert M.sicn(x2, t2).min() > M.FLOOR
    # the part's surface: the same triangles on the same nodes, at the same places
    before = np.unique(np.sort(M._boundary_faces(tets), axis=1), axis=0)
    after = np.unique(np.sort(M._boundary_faces(t2), axis=1), axis=0)
    assert np.array_equal(before, after) and np.allclose(x2[:len(xyz)][bnd], bad_xyz[bnd])
    # the material kept, and every place named
    assert M._volumes(x2, t2).sum() == pytest.approx(M._volumes(xyz, tets).sum(), rel=1e-9)
    assert rec["places"] and all(len(p["at_mm"]) == 3 for p in rec["places"])
    assert "mended where they were" in M.words(rec)
    # the same input, the same mend (deterministic)
    x3, t3, _ = M.mend(bad_xyz, tets, gmsh=model, locked=np.ones(len(xyz), bool) if locked else None)
    assert np.array_equal(t2, t3) and np.array_equal(x2, x3)


def test_gmshs_own_volume_is_mended_and_written_back(model):
    xyz, tets, _ = _arrays(model)
    bad_xyz, bnd = _flatten(xyz, tets, 6, seed=3)
    tags, _c, _p = model.model.mesh.getNodes()
    for t, p in zip(tags.tolist(), bad_xyz, strict=True):
        model.model.mesh.setNode(int(t), p.tolist(), [])
    (vol,) = [t for _d, t in model.model.getEntities(3)]
    recs = M.mend_model(model, [vol], names_of=lambda pts: ["Face_1"] * len(pts))
    assert recs and recs[0]["mended"] == recs[0]["elements"] and recs[0]["places"][0]["face"] == "Face_1"
    etags, _n = model.model.mesh.getElementsByType(4, vol)
    assert min(model.model.mesh.getElementQualities(list(etags), "minSICN")) > M.FLOOR
    # no node left without an element
    used = set(np.asarray(_n).tolist())
    inner, _c, _p = model.model.mesh.getNodes(3, vol, includeBoundary=False)
    assert set(np.asarray(inner).tolist()) <= used



def _corner_pushed_in(xyz, tets, by):
    """The mesh with its corner at the origin pushed to `by`, far inside the part, its elements first in the rows: the spike goes
    out through the far side of every hole cut round them, so the skin of that hole crosses itself."""
    k = int(np.argmin(np.linalg.norm(xyz, axis=1)))
    xyz = xyz.copy()
    xyz[k] = by
    first = (tets == k).any(axis=1)
    return xyz, np.vstack([tets[first], tets[~first]]), k


def test_a_hole_gmsh_will_not_fill_is_named_and_the_next_ones_are_filled(model):
    xyz, tets, _ = _arrays(model)
    # two nodes inside, far from the corner and from each other, made flat
    bnd = np.zeros(len(xyz), bool)
    bnd[np.unique(M._boundary_faces(tets))] = True
    ptr, owner = M._node_tets(tets, len(xyz))
    for at in ((0.022, 0.022, 0.002), (0.025, 0.006, 0.002)):
        v = int(np.flatnonzero(~bnd)[np.argmin(np.linalg.norm(xyz[~bnd] - at, axis=1))])
        t = tets[owner[ptr[v]]]
        a, b, c = xyz[t[M._FACES[int(np.flatnonzero(t == v)[0])]]]
        n = np.cross(b - a, c - a) / np.linalg.norm(np.cross(b - a, c - a))
        xyz[v] -= n * float(np.dot(xyz[v] - a, n))
    xyz, tets, corner = _corner_pushed_in(xyz, tets, (0.014, 0.013, 0.002))
    new_xyz, new_tets, rec = M.mend(xyz, tets, gmsh=gmsh)
    left = new_tets[M.sicn(new_xyz, new_tets) <= M.FLOOR]
    assert len(left) and np.linalg.norm(new_xyz[left].mean(axis=1), axis=1).max() < 0.006      # (only those at the corner)
    assert rec["remeshed_cavities"] == 2 and rec["left"] == len(left)
    assert sum(p["elements"] for p in rec["not_filled"]) == len(left)
    for p in rec["not_filled"]:
        assert np.linalg.norm(p["at_mm"]) < 6 and "intersect" in p["why"] and "surface 1" not in p["why"], p
    said = M.holes_words([rec])
    assert said.startswith("2 hole(s) cut round them were filled again; at ") and "gmsh did not fill the hole" in said and " mm (" in said


def test_the_engineers_own_mend_says_which_holes_were_filled_and_which_not(monkeypatch):
    from meshpipeline.engineer.routes import gmsh_fea as GFEA
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("millimetres")
        gmsh.model.occ.addBox(0, 0, 0, 30, 30, 30)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 3)
        gmsh.option.setNumber("Mesh.MeshSizeMin", 3)
        gmsh.model.mesh.generate(3)
        inner, xyz, _p = gmsh.model.mesh.getNodes(3, 1)
        xyz = xyz.reshape(-1, 3)
        for at in ((21, 21, 21), (21, 9, 21)):
            i = int(np.argmin(np.linalg.norm(xyz - at, axis=1)))
            j = int(np.argsort(np.linalg.norm(xyz - xyz[i], axis=1))[1])
            gmsh.model.mesh.setNode(int(inner[i]), (0.03 * xyz[i] + 0.97 * xyz[j]).tolist(), [])
        corner = next(t for _d, t in gmsh.model.getEntities(0) if np.allclose(gmsh.model.getValue(0, t, []), 0))
        gmsh.model.mesh.setNode(int(gmsh.model.mesh.getNodes(0, corner)[0][0]), [16, 17, 15], [])
        monkeypatch.setattr(M, "_shape_smooth", lambda *a: (0, 0))          # (the holes alone, no node moved first)
        result: dict = {"applied": []}
        GFEA._own_pass(gmsh, {"id": "O1", "op": "optimise", "method": "mend"}, result)
    finally:
        gmsh.finalize()
    note = result["applied"][0]["note"]
    n = int(note.split(" hole(s) cut round them were filled again")[0].rsplit(" ", 1)[1])
    assert n >= 2 and "gmsh did not fill the hole" in note and "intersect" in note, note
    x, y, z = (float(v) for v in note.split(" elements at ")[-1].split(" mm")[0].split(", ")) if " elements at " in note else (
        float(v) for v in note.split(" were: ")[1].split(" at ")[1].split(" mm")[0].split(", "))
    assert max(x, y, z) < 12 and min(x, y, z) > 0, note             # (in the part's own millimetres)
