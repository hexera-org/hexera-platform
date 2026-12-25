# Responsibility: The light stage views' writer (render/stage_views) and its hook (ws_tools/stage_views_hook) on small
#   synthetic meshes of every cell kind - tetrahedra, hexahedra, prisms with hexahedra, and OpenFOAM polyMeshes (a flow
#   case in its far-field box, a wall with five layers): what each payload keeps, measured with the product's figures,
#   the cut plane and its two halves, the far field's outline, the layers counted, the face budget, the unit, and that a
#   view which fails is skipped and never fails the build.
from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np
import pytest
from tests.foam_fixtures import write_volume_polymesh

from meshpipeline.render import stage_views as SV

_HEX = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]


def grid(xs, ys, zs):
    """A structured grid: points (P, 3) and its hexahedra (VTK order)."""
    X, Y, Z = np.meshgrid(np.asarray(xs, float), np.asarray(ys, float), np.asarray(zs, float), indexing="ij")
    P = np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)
    nid = np.arange(len(P)).reshape(len(xs), len(ys), len(zs))
    nx, ny, nz = len(xs) - 1, len(ys) - 1, len(zs) - 1
    H = np.stack([nid[i:nx + i, j:ny + j, k:nz + k].ravel() for i, j, k in _HEX], 1)
    return P, H


def tets_of(P, H):
    """Each hexahedron as six positive tetrahedra (along its 0-6 diagonal)."""
    paths = [(0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)]
    T = np.concatenate([H[:, list(p)] for p in paths])
    p = P[T]
    det = np.einsum("ij,ij->i", np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), p[:, 3] - p[:, 0])
    T[det < 0] = T[det < 0][:, [0, 2, 1, 3]]
    return T


def decode_sizes(s):
    import base64
    return np.frombuffer(base64.b64decode(s["sizes_b64"]), np.uint8)


def values(s):
    import base64
    return np.frombuffer(base64.b64decode(s["values_b64"]), "<f4")


def by_side(p):
    return {(s["role"], s["side"]): s for s in p["surfaces"]}


# ----------------------------------------------------------------------------------------------------- solid meshes
def test_a_tetrahedral_solid_has_its_surface_with_the_fea_shape_and_its_cut():
    P, H = grid(np.linspace(0, 100, 11), np.linspace(0, 20, 3), np.linspace(0, 10, 2))
    v = SV.from_cells(P, [tets_of(P, H)])
    got = SV.payloads(v)
    assert set(got) == {"surface", "volume_cut"}                       # a solid has no far field and no layers
    s = got["surface"]
    assert s["units"] == "mm" and s["cells"] == len(H) * 6 and not s["decimated"]
    m = s["measure"]
    assert m["key"] == "scaled_jacobian" and m["low"] and m["limit"] == pytest.approx(0.1)
    vals = values(s["surfaces"][0])
    assert len(vals) == s["surfaces"][0]["n"] == s["faces"] and 0 < vals.min() <= vals.max() <= 1.0
    c = got["volume_cut"]
    assert c["cut"] == {"axis": 0, "at": 50.0, "flow": False}           # square to the longest axis, at its middle
    sides = by_side(c)
    assert {("cut", 0), ("part", -1), ("part", 1)} == set(sides)
    # the plane's faces are whole cell faces (triangles of the tetrahedra), both halves' skins together the surface
    assert set(decode_sizes(sides[("cut", 0)])) == {3}
    assert sides[("part", -1)]["n"] + sides[("part", 1)]["n"] == s["faces"]


def test_a_hexahedral_solid_is_measured_by_non_orthogonality_and_cut_into_quads():
    P, H = grid(np.linspace(0, 30, 4), np.linspace(0, 60, 7), np.linspace(0, 30, 4))
    v = SV.from_cells(P, [H])
    got = SV.payloads(v)
    assert got["surface"]["measure"]["key"] == "non_ortho" and not got["surface"]["measure"]["low"]
    assert got["surface"]["measure"]["max"] < 1.0                      # a straight grid is orthogonal
    c = got["volume_cut"]
    assert c["cut"]["axis"] == 1 and c["cut"]["at"] == 30.0
    cut = by_side(c)[("cut", 0)]
    assert set(decode_sizes(cut)) == {4} and cut["n"] == 3 * 3            # one layer of 3 x 3 hexahedra on the plane


def test_prisms_and_hexahedra_together():
    P, H = grid(np.linspace(0, 40, 5), np.linspace(0, 10, 2), np.linspace(0, 10, 2))
    prisms = np.concatenate([H[:2][:, [0, 1, 2, 4, 5, 6]], H[:2][:, [0, 2, 3, 4, 6, 7]]])
    v = SV.from_cells(P, [H[2:], prisms])
    got = SV.payloads(v)
    assert v.tets is None and got["surface"]["measure"]["key"] == "non_ortho"
    assert by_side(got["volume_cut"])[("cut", 0)]["n"] >= 1


def test_a_big_surface_is_merged_down_to_the_budget_keeping_the_worst_value(monkeypatch):
    P, H = grid(np.linspace(0, 100, 41), np.linspace(0, 100, 41), np.linspace(0, 5, 2))
    v = SV.from_cells(P, [H])
    q = (np.linspace(0, 1, v.n_cells), {"key": "x", "label": "x", "limit": 0.5, "low": True})
    monkeypatch.setattr(SV, "MAX_FACES", 400)
    small = SV.pack(v.points, *SV._faces_of(v, v.n_internal + np.flatnonzero(v.wall)),
                    q[0][v.owner[v.n_internal + np.flatnonzero(v.wall)]], budget=400)
    assert small["decimated"] and small["n"] <= 400 and set(decode_sizes(small)) == {3}
    # a merged triangle wears the worst of the faces that made it: the low end stays low
    full = q[0][v.owner[v.n_internal + np.flatnonzero(v.wall)]]
    assert values(small).min() < np.quantile(full, 0.1)


def test_a_mesh_in_metres_is_read_in_millimetres_by_the_parts_size():
    P, H = grid(np.linspace(0, 0.1, 3), np.linspace(0, 0.02, 2), np.linspace(0, 0.01, 2))
    v = SV.from_cells(P, [H])
    SV._rescale(v, float(np.linalg.norm([100, 20, 10])))
    assert v.points.max() == pytest.approx(100.0)


# ------------------------------------------------------------------------------------------------- flow polyMeshes
def flow_case(tmp: Path, layers: bool = False):
    """A box 0..60 x 0..40 x 0..30 with a block 20..40 x 15..25 x 0..10 taken out (the part, on the floor as a wall);
    with `layers` five thin cells stacked on the floor instead (the wall with its layers)."""
    if layers:
        zs = np.concatenate([[0.0], np.cumsum([0.1 * 1.2 ** k for k in range(5)]), [2.0, 5.0, 10.0]])
        P, H = grid(np.linspace(0, 10, 6), np.linspace(0, 10, 6), zs)
        groups = {"floor": "wall", "top": "patch", "sides": "patch"}
    else:
        P, H = grid(np.linspace(0, 60, 13), np.linspace(0, 40, 9), np.linspace(0, 30, 7))
        c = P[H].mean(1)
        H = H[~((c[:, 0] > 20) & (c[:, 0] < 40) & (c[:, 1] > 15) & (c[:, 1] < 25) & (c[:, 2] < 10))]
        groups = {"part": "wall", "inlet": "patch", "outlet": "patch", "farfield": "patch"}
    v = SV.from_cells(P, [H])
    fc = SV._face_centres(v)[v.n_internal:]
    names = list(groups)
    if layers:
        on = np.where(np.abs(fc[:, 2]) < 1e-9, 0, np.where(np.abs(fc[:, 2] - 10) < 1e-9, 1, 2))
    else:
        x = fc[:, 0]
        box = ((np.abs(x) < 1e-9) | (np.abs(x - 60) < 1e-9) | (np.abs(fc[:, 1]) < 1e-9) | (np.abs(fc[:, 1] - 40) < 1e-9)
               | (np.abs(fc[:, 2]) < 1e-9) | (np.abs(fc[:, 2] - 30) < 1e-9))
        # the faces round the taken-out block are the part's; the box's: inlet (x = 0), outlet (x = 60), far field
        on = np.where(~box, 0, np.where(np.abs(x) < 1e-9, 1, np.where(np.abs(x - 60) < 1e-9, 2, 3)))
    v.patch_of = on.astype(np.int64)
    v.patch_names = names
    d = write_volume_polymesh(tmp / "constant" / "polyMesh", v, groups)
    return d


def test_a_flow_case_has_its_far_field_box_and_a_cut_round_the_part(tmp_path):
    d = flow_case(tmp_path)
    v = SV.from_polymesh(d)
    assert v.patch_names == ["part", "inlet", "outlet", "farfield"]
    assert v.wall.sum() == np.count_nonzero(v.patch_of == 0)            # the part is its wall; the box bounds the fluid
    assert SV.part_box(v) == pytest.approx([20, 40, 15, 25, 0, 10])    # read in metres, given in mm
    got = SV.payloads(v)
    f = got["far_field"]
    assert f["domain_mm"] == pytest.approx([0, 60, 0, 40, 0, 30]) and f["patches"] == ["farfield", "inlet", "outlet"]
    assert [s["role"] for s in f["surfaces"]] == ["part"] and f["lines"][0]["n"] >= 12   # the box's outline at least
    assert f["surfaces"][0]["box"] == pytest.approx([20, 40, 15, 25, 0, 10])
    c = got["volume_cut"]
    assert c["cut"]["flow"] and c["cut"]["axis"] == 0 and c["cut"]["at"] == pytest.approx(30.0)
    cut = by_side(c)[("cut", 0)]
    # only the cells next to the part, not the box's whole plane
    reach = max(SV.CUT_REACH * 20, 3 * 5.0)
    b = cut["box"]
    assert b[2] >= 15 - reach - 5 and b[3] <= 25 + reach + 5 and b[5] <= 10 + reach + 5, b
    # the box's own sides are never the part's skin
    for s in c["surfaces"]:
        if s["role"] == "part":
            assert s["box"][1] <= 40 + 1e-6 and s["box"][3] <= 25 + 1e-6


def test_the_layers_each_wall_face_got_are_counted_by_the_census(tmp_path):
    d = flow_case(tmp_path, layers=True)
    v = SV.from_polymesh(d)
    counts, cover = SV.layer_counts(d, v, 5)
    assert counts is not None and len(counts) == 25 and set(counts.tolist()) == {5.0} and cover == 100.0
    got = SV.payloads(v, polymesh=d, asked=5)
    lay = got["layers"]
    assert lay["measure"]["asked"] == 5 and lay["cover_pct"] == 100.0 and values(lay["surfaces"][0]).min() == 5
    # asked for more than were built: the cover says so
    counts, cover = SV.layer_counts(d, v, 8)
    more = SV.layers(v, counts, 8, cover)
    assert more["cover_pct"] == pytest.approx(62.5)


def test_layers_are_not_counted_without_an_ask_or_on_a_binary_mesh(tmp_path):
    d = flow_case(tmp_path, layers=True)
    v = SV.from_polymesh(d)
    assert SV.layer_counts(d, v, 0) == (None, None)
    assert "layers" not in SV.payloads(v, polymesh=d, asked=None)
    (d / "owner").write_text((d / "owner").read_text().replace("format      ascii", "format      binary"))
    assert SV.layer_counts(d, v, 5) == (None, None)
    assert SV.layers(v, None, 5)["surfaces"][0]["n"] == 25 and "measure" not in SV.layers(v, None, 5)


def test_asked_layers_from_the_build_commands():
    assert SV.asked_layers([{"op": "size"}, {"op": "layers", "count": 5}]) == 5
    assert SV.asked_layers([{"op": "layers"}]) is None and SV.asked_layers(None) is None


# --------------------------------------------------------------------------------------------------------- storing
class Store:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def upload_file(self, *, local_path, object_key, content_type=None, metadata=None):
        self.objects[object_key] = Path(local_path).read_bytes()

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise KeyError(object_key)
        return self.objects[object_key]


def test_a_finished_polymesh_build_is_kept_with_its_index(tmp_path):
    d = flow_case(tmp_path)
    store = Store()
    kept = SV.keep_build("job1", {"id": "b1", "ok": True, "mesh_path": str(d)}, tmp_path / "w", store=store)
    assert set(kept) == {"surface", "volume_cut", "far_field"} and all(0 < n < 400_000 for n in kept.values())
    p = json.loads(gzip.decompress(store.objects["jobs/job1/stage_views/b1/far_field.json.gz"]))
    assert p["kind"] == "far_field" and p["version"] == SV.VERSION
    SV.keep_build("job1", {"id": "b2", "ok": True, "mesh_path": str(d)}, tmp_path / "w", store=store)
    assert set(SV.read_index("job1", store=store)) == {"b1", "b2"}
    assert not list((tmp_path / "w").glob("*.tmp"))                     # no scratch left behind


def test_a_view_that_fails_is_skipped_never_the_build(tmp_path, monkeypatch):
    d = flow_case(tmp_path)
    store = Store()
    monkeypatch.setattr(SV, "volume_cut", lambda v: 1 / 0)
    kept = SV.keep_build("job2", {"id": "b1", "ok": True, "mesh_path": str(d)}, tmp_path, store=store)
    assert "volume_cut" not in kept and "surface" in kept
    # no mesh, a failed build, a bad id, a mesh that cannot be read: nothing kept, nothing raised
    for b in ({"id": "b1", "ok": False, "mesh_path": str(d)}, {"id": "b1", "ok": True},
              {"id": "../x", "ok": True, "mesh_path": str(d)},
              {"id": "b1", "ok": True, "mesh_path": str(tmp_path / "nothing" / "polyMesh")}):
        assert SV.keep_build("job2", b, tmp_path, store=store) == {}
    (d / "faces").write_text("garbage")
    assert SV.keep_build("job2", {"id": "b3", "ok": True, "mesh_path": str(d)}, tmp_path, store=store) == {}


def test_the_index_reads_nothing_it_does_not_know():
    store = Store()
    store.objects["jobs/j/stage_views/index.json"] = json.dumps(
        {"b1": {"surface": 10, "evil": 3}, "../b": {"surface": 1}, "b2": "x"}).encode()
    assert SV.read_index("j", store=store) == {"b1": {"surface": 10}}
    assert SV.read_index("missing", store=store) == {}


def test_the_hook_runs_beside_the_build_and_the_job_end_waits(tmp_path, monkeypatch):
    import threading

    from meshpipeline.engineer.ws_tools import stage_views_hook as H
    seen, gate = [], threading.Event()

    def keep(job, build, folder, diag_mm=None, choose=None):
        gate.wait(5)
        seen.append((job, build["id"], folder.name, diag_mm))
    monkeypatch.setattr(SV, "keep_build", keep)
    (tmp_path / "scene").mkdir()
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"diag_mm": 254.0}))
    assert H.start("j9", {"id": "b1", "ok": False, "mesh_path": "x"}, tmp_path) is None
    th = H.start("j9", {"id": "b1", "ok": True, "mesh_path": "x"}, tmp_path)
    assert th is not None and not th.daemon and seen == []            # the build goes on while it works
    gate.set()
    H.wait("j9", timeout=5)
    assert seen == [("j9", "b1", "stage_views", 254.0)]


def test_an_assemblys_cut_moves_onto_material_when_its_middle_falls_between_bodies():
    """two blocks far apart along the long axis (an assembly's ends): the middle of the box is empty air, so the plane
    goes through the middle of the block nearest it and the cut shows its cells"""
    P1, H1 = grid(np.linspace(0, 20, 5), np.linspace(0, 10, 3), np.linspace(0, 10, 3))
    P2, H2 = grid(np.linspace(180, 200, 5), np.linspace(0, 10, 3), np.linspace(0, 10, 3))
    v = SV.from_cells(np.concatenate([P1, P2]), [np.concatenate([H1, H2 + len(P1)])])
    c = SV.volume_cut(v)
    assert c["cut"]["axis"] == 0 and (5 <= c["cut"]["at"] <= 15 or 185 <= c["cut"]["at"] <= 195), c["cut"]
    assert by_side(c)[("cut", 0)]["n"] == 2 * 2


def test_equal_face_rows_are_grouped_as_numpy_groups_them():
    from meshpipeline.render.volume_quality import _same_rows
    k = np.sort(np.random.default_rng(3).integers(-1, 6, (4000, 4)), axis=1)
    _u, inv, n = np.unique(k, axis=0, return_inverse=True, return_counts=True)
    got, m = _same_rows(k)
    assert (got == np.asarray(inv).reshape(-1)).all() and (m == n).all()


def test_an_assembly_whose_bodies_share_a_face_three_ways_still_has_its_pictures():
    """Two bodies that pass into each other, meshed on their own over shared nodes: a face stands on three cells. The
    strict reading (verdicts) refuses it; the pictures pair the cells on its two sides and draw the third's own face."""
    import pytest

    from meshpipeline.render.face_quality import UnreadableMesh
    from meshpipeline.render.volume_quality import mesh_from_volume
    P = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [0, 0, -1], [.2, .2, 2]], float)
    T = np.array([[0, 1, 2, 3], [0, 1, 2, 4], [0, 1, 2, 5]])
    with pytest.raises(UnreadableMesh):
        mesh_from_volume(P, [T], [])
    v = SV.from_cells(P, [T])
    assert v.n_internal == 1 and v.n_cells == 3 and v.n_faces == 11
    pair = {int(v.owner[0]), int(v.neighbour[0])}
    assert 1 in pair                                              # the one cell below, with one of the two above
    made = SV.payloads(v)
    assert made["surface"]["surfaces"][0]["n"] == 10 and "volume_cut" in made
    # the same with a quad face: hexahedra
    Q = np.array([[x, y, z] for z in (0, 1, -1, 2) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))], float)
    H = np.array([[0, 1, 2, 3, 4, 5, 6, 7], [8, 9, 10, 11, 0, 1, 2, 3], [0, 1, 2, 3, 12, 13, 14, 15]])
    w = SV.from_cells(Q, [H])
    assert w.n_internal == 1 and 1 in {int(w.owner[0]), int(w.neighbour[0])}


# ------------------------------------------------------------------------------------------- the place a build stopped at
def _strip(length=200.0, wide=20.0):
    """A plate of two triangles as long as itself."""
    X = np.array([[0, 0, 0], [length, 0, 0], [length, wide, 0], [0, wide, 0]], float)
    return X, np.array([[0, 1, 2], [0, 2, 3]])


def _area(X, T):
    return np.linalg.norm(np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]]), axis=1) / 2


def test_only_the_place_is_red_on_triangles_as_long_as_the_part():
    X, T = _strip()
    at = np.array([[150.0, 10.0, 0.0]])
    P, tri, red, cut = SV.place_red(X, T, at, 4.0)
    a = _area(P, tri)
    assert cut and np.isclose(a.sum(), 4000.0)                       # (cut up, nothing lost and nothing twice)
    assert 0.6 * np.pi * 16 < a[red > 0].sum() < 1.6 * np.pi * 16
    assert np.linalg.norm(P[tri[red > 0]].reshape(-1, 3) - at, axis=1).max() < 8.0
    # a place far smaller than any triangle there, and one a little off the surface: still one red spot
    assert SV.place_red(X, T, at + [0, 0, 30.0], 4.0)[2].sum() >= 1


def test_the_stop_is_the_whole_part_with_every_place_red_from_the_given_side():
    X, T = _strip()
    look = {"dir": [0.0, 0.0, 1.0], "up": [0.0, 1.0, 0.0]}
    p = SV.stopped(X, T, [{"at_mm": [20, 10, 0], "across_mm": 0.7}, {"at_mm": [150, 10, 0]}], look)
    (s,) = p["surfaces"]
    vals = np.frombuffer(__import__("base64").b64decode(s["values_b64"]), "<f4")
    assert p["kind"] == "stop" and p["places"] == 2 and p["look"] == look and s["n"] == len(vals)
    assert 0 < vals.sum() < len(vals) and s["decimated"]              # (its pieces' edges are none of the mesh's: none is drawn)
    assert np.allclose(s["box"], [0, 200, 0, 20, 0, 0])
    assert SV.stopped(X, T, [{"faces": ["F1"]}], look) is None        # no place known: no picture


class _Stopped:
    def __init__(self, folder, stop):
        self.dir, self.job_id, self.stop, self.t = folder, "j7", stop, {}

    def _stopped_at(self, bid):
        return self.stop


def _stop_kept(tmp_path, monkeypatch, spot, build=None):
    import asyncio

    from meshpipeline.contracts import object_storage as OS
    from meshpipeline.engineer.ws_tools import stage_views_hook as H
    store = Store()
    monkeypatch.setattr(OS, "get_object_store", lambda: store)
    X, T = _strip()
    (tmp_path / "scene").mkdir(exist_ok=True)
    np.savez(tmp_path / "scene" / "scene.npz", X=X, T=T, F=np.ones(len(T), int))
    s = _Stopped(tmp_path, None if spot is None else ("b1", spot, None))
    asyncio.run(H.keep_stage_views(s, {"id": "b1", "ok": False, "job_id": "j7", **(build or {})}))
    H.wait("j7", timeout=30)
    return store


def _payload(store, name, bid="b1"):
    return json.loads(gzip.decompress(store.objects[f"jobs/j7/stage_views/{bid}/{name}.json.gz"]))


def test_a_stopped_build_keeps_its_place_and_the_steps_it_finished(tmp_path, monkeypatch):
    place = {"places": [{"at_mm": [150.0, 10.0, 0.0], "how_many": 3, "across_mm": 0.7}]}
    # nothing left behind: the place on the part itself
    store = _stop_kept(tmp_path, monkeypatch, place)
    assert SV.read_index("j7", store=store)["b1"].keys() == {"stop"}
    look = _payload(store, "stop")["look"]
    assert np.isclose(np.linalg.norm(look["dir"]), 1, atol=1e-3) and abs(np.dot(look["dir"], look["up"])) < 1e-3
    assert look["dir"][0] > 0.5                                        # (from the side the place lies on)
    # its whole mesh kept, a stop all the same: the steps that made it are pictured as any build's are
    d = flow_case(tmp_path / "builds" / "b1" / "case" / "constant")
    if d != tmp_path / "builds" / "b1" / "case" / "constant" / "polyMesh":
        d.rename(tmp_path / "builds" / "b1" / "case" / "constant" / "polyMesh")
    store = _stop_kept(tmp_path, monkeypatch, {**place, "finished_mesh_kept": True})
    assert SV.read_index("j7", store=store)["b1"].keys() == {"stop", "surface", "volume_cut", "far_field"}
    # stopped by the user, or no stop told: nothing
    assert not _stop_kept(tmp_path, monkeypatch, place, {"stopped": True}).objects
    assert not _stop_kept(tmp_path, monkeypatch, None).objects


def test_the_wall_a_build_had_meshed_is_its_surface_steps_picture(tmp_path, monkeypatch):
    from meshpipeline.engineer import spot_pictures as SP
    X, T = _strip()
    monkeypatch.setattr(SP, "surface_in", lambda out: (X, T, SP.MESHED[0]))
    spot = {"places": [{"at_mm": [150.0, 10.0, 0.0]}]}
    store = _stop_kept(tmp_path, monkeypatch, spot)
    p = _payload(store, "surface")
    assert p["kind"] == "surface" and p["faces"] == len(T) and "measure" not in p
    # what the mesher was given is no mesh: it is not shown as one
    monkeypatch.setattr(SP, "surface_in", lambda out: (X, T, "the triangles the mesher was given"))
    assert SV.read_index("j7", store=_stop_kept(tmp_path, monkeypatch, spot))["b1"].keys() == {"stop"}
