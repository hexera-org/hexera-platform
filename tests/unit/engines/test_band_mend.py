"""LAD-cfd-tmp95: the worst band faces squared where they are (engines/bodyfit/band_mend.py), on small polyMeshes
written here (no OpenFOAM needed)."""
from __future__ import annotations

import re
import struct
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.contracts.quality_limits import SKEWNESS_LIMIT
from meshpipeline.engines import cfd_cell_measures as CM
from meshpipeline.engines.bodyfit import band_mend as B

# #
# a cube cut into 12 tetrahedra round one inner point (the band's free point), written as a polyMesh
# #

_CORNERS = np.array([[x, y, z] for z in (0.0, 1.0) for y in (0.0, 1.0) for x in (0.0, 1.0)]) * 0.01
_SQUARES = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
_HEAD = ("/*--------------------------------*- C++ -*----------------------------------*\\\n"
         "| test banner                                                                 |\n"
         "\\*---------------------------------------------------------------------------*/\n"
         "FoamFile\n{{\n    version     2.0;\n    format      {fmt};\n"
         "    arch        \"LSB;label=32;scalar=64\";\n    class       {cls};\n    location    \"constant/polyMesh\";\n"
         "    object      {obj};\n}}\n// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n\n")
_TAIL = "\n\n// ************************************************************************* //\n"


def _tets(centre) -> tuple[np.ndarray, list[list[tuple]]]:
    """The cube's corners and the inner point (8), and the 12 tetrahedra (each a list of faces)."""
    P = np.vstack([_CORNERS, np.asarray(centre, float)])
    cells = []
    for a, b, c, d in _SQUARES:
        for tri in ((a, b, c), (a, c, d)):
            cells.append([tri, (8, tri[0], tri[1]), (8, tri[1], tri[2]), (8, tri[2], tri[0])])
    return P, cells


def _merge(cells: list, i: int, j: int) -> list:
    """Cells i and j made one polyhedron (their shared face dropped)."""
    keys_i = {frozenset(f) for f in cells[i]}
    shared = keys_i & {frozenset(f) for f in cells[j]}
    poly = [f for f in cells[i] + cells[j] if frozenset(f) not in shared]
    return [c for k, c in enumerate(cells) if k not in (i, j)] + [poly]


def _polymesh(P: np.ndarray, cells: list) -> dict:
    """faces (oriented out of their owner), owner, neighbour, the boundary faces last (one patch)."""
    seen: dict = {}
    for ci, faces in enumerate(cells):
        cen = P[sorted({v for f in faces for v in f})].mean(0)
        for f in faces:
            fc = P[list(f)].mean(0)
            nrm = np.cross(P[f[1]] - P[f[0]], P[f[2]] - P[f[0]])
            ff = tuple(f) if np.dot(nrm, fc - cen) > 0 else tuple(reversed(f))
            seen.setdefault(frozenset(f), []).append((ci, ff))
    inner = sorted(((min(a[0], b[0]), max(a[0], b[0]), a[1] if a[0] < b[0] else b[1])
                    for a, b in (v for v in seen.values() if len(v) == 2)))
    bnd = sorted((v[0][0], v[0][1]) for v in seen.values() if len(v) == 1)
    return {"points": P, "faces": [f for _o, _n, f in inner] + [f for _o, f in bnd],
            "owner": [o for o, _n, _f in inner] + [o for o, _f in bnd], "neighbour": [n for _o, n, _f in inner],
            "n_inner": len(inner), "n_bnd": len(bnd)}


def _write(case: Path, pm_: dict, binary: bool = False) -> Path:
    pm = case / "constant" / "polyMesh"
    pm.mkdir(parents=True, exist_ok=True)
    fmt = "binary" if binary else "ascii"
    nP, nC = len(pm_["points"]), max(pm_["owner"]) + 1
    note = (f"    note        \"nPoints:{nP}  nCells:{nC}  nFaces:{len(pm_['faces'])}  "
            f"nInternalFaces:{pm_['n_inner']}\";\n")

    def head(cls, obj, extra=""):
        h = _HEAD.format(fmt=fmt, cls=cls, obj=obj)
        return h.replace("    object", extra + "    object") if extra else h

    def put(name, cls, items, kind, extra=""):
        with open(pm / name, "wb") as fh:
            fh.write(head(cls, name, extra).encode())
            if binary:
                arr = np.asarray(items, dtype="<f8" if kind == "f" else "<i4")
                fh.write(f"{len(items)}\n(".encode() + arr.tobytes() + b")")
            elif kind == "f":
                fh.write((f"{len(items)}\n(\n" + "\n".join(f"({x:.12g} {y:.12g} {z:.12g})" for x, y, z in items)
                          + "\n)").encode())
            else:
                fh.write((f"{len(items)}\n(\n" + "\n".join(str(v) for v in items) + "\n)").encode())
            fh.write(_TAIL.encode())

    put("points", "vectorField", pm_["points"].tolist(), "f")
    put("owner", "labelList", pm_["owner"], "i", note)
    put("neighbour", "labelList", pm_["neighbour"], "i", note)
    if binary:
        offs = np.concatenate([[0], np.cumsum([len(f) for f in pm_["faces"]])]).astype("<i4")
        labs = np.array([v for f in pm_["faces"] for v in f], "<i4")
        with open(pm / "faces", "wb") as fh:
            fh.write(head("faceCompactList", "faces").encode())
            fh.write(f"{len(offs)}\n(".encode() + offs.tobytes() + b")\n\n")
            fh.write(f"{len(labs)}\n(".encode() + labs.tobytes() + b")")
            fh.write(_TAIL.encode())
    else:
        with open(pm / "faces", "w") as fh:
            fh.write(head("faceList", "faces"))
            fh.write(f"{len(pm_['faces'])}\n(\n" + "\n".join(f"{len(f)}({' '.join(map(str, f))})"
                                                              for f in pm_["faces"]) + "\n)" + _TAIL)
    with open(pm / "boundary", "w") as fh:
        fh.write(_HEAD.format(fmt="ascii", cls="polyBoundaryMesh", obj="boundary"))
        fh.write(f"1\n(\n    walls\n    {{\n        type wall;\n        nFaces {pm_['n_bnd']};\n"
                 f"        startFace {pm_['n_inner']};\n    }}\n)" + _TAIL)
    return pm


#: the inner point pulled towards one edge of the cube: the tetrahedra there go flat (worst face 64.1 degrees; 35.3
#: with the point at the centre)
_OFF_CENTRE = [0.0085, 0.0050, 0.0012]
LIMIT = 50.0


def _worst(case: Path) -> float:
    m = CM.read(case)
    _v, cc = CM.volumes_and_centres(m)
    return float(B.face_non_ortho(m, m["points"], cc).max())


@pytest.fixture
def bad_case(tmp_path: Path) -> Path:
    _write(tmp_path / "bad", _polymesh(*_tets(_OFF_CENTRE)))
    return tmp_path / "bad"


def test_synthetic_mesh_reads_and_is_bad_off_centre(tmp_path: Path, bad_case: Path):
    _write(tmp_path / "good", _polymesh(*_tets([0.005, 0.005, 0.005])))
    m = CM.read(bad_case)
    assert m is not None and m["n_cells"] == 12 and len(m["neighbour"]) == 18
    assert np.all(CM.kind_of_cells(m) == 2)
    assert _worst(tmp_path / "good") < LIMIT < _worst(bad_case)


def test_a_bad_tet_pair_is_squared_and_only_the_free_point_moves(bad_case: Path):
    pm = bad_case / "constant" / "polyMesh"
    raw0 = (pm / "points").read_bytes()
    before = _worst(bad_case)
    limit = LIMIT
    rec = B.mend_non_ortho(bad_case, limit)
    assert rec["changed"] and not rec.get("why"), rec
    assert rec["faces_over_before"] > 0 and rec["faces_over_after"] == 0 and rec["left"] == []
    assert rec["max_before"] == pytest.approx(before, abs=1e-3)
    assert rec["max_after"] <= limit
    assert rec["points_moved"] == 1 and rec["format"] == "ascii"
    assert rec["volume_share_min"] >= B.MIN_VOLUME_SHARE
    assert rec["skew_max_changed_after"] <= max(rec["skew_max_changed_before"], SKEWNESS_LIMIT)
    # measured again from the file written: the same worst figure, the corners exactly where they were
    assert _worst(bad_case) == pytest.approx(rec["max_after"], abs=1e-3)
    raw1 = (pm / "points").read_bytes()
    lines0, lines1 = raw0.split(b"\n"), raw1.split(b"\n")
    assert len(lines0) == len(lines1)
    changed = [i for i, (a, b) in enumerate(zip(lines0, lines1)) if a != b]
    assert len(changed) == 1                           # only the inner point's line; header and trailer as they were
    assert raw1.startswith(raw0[: raw0.index(b"\n9\n(")])
    assert raw1.endswith(_TAIL.encode())
    assert not list(pm.glob(".points*"))


def test_a_pinned_pair_of_the_fill_is_joined(tmp_path: Path):
    P, cells = _tets(_OFF_CENTRE)
    pmesh = _polymesh(P, _merge(cells, 4, 5))
    pm = _write(tmp_path / "pinned", pmesh)
    before = CM.read(tmp_path / "pinned")
    rec = B.mend_non_ortho(tmp_path / "pinned", LIMIT)
    after = CM.read(tmp_path / "pinned")
    assert rec["changed"] and rec["joined_in_the_fill"] >= 1 and rec["points_moved"] == 0
    assert after["n_cells"] == before["n_cells"] - rec["joined_in_the_fill"] and np.array_equal(after["points"], before["points"])
    assert rec["faces_over_after"] < rec["faces_over_before"] and _worst(tmp_path / "pinned") <= rec["max_before"]
    assert len(rec["left"]) == rec["faces_over_after"] and (pm / "boundary").exists()


def test_a_pinned_pair_is_reported_not_fixed_and_the_mesh_is_untouched(tmp_path: Path):
    P, cells = _tets(_OFF_CENTRE)
    # two tetrahedra round the inner point made one polyhedron: the inner point is now on the join (pinned)
    pmesh = _polymesh(P, _merge(cells, 4, 5))
    pm = _write(tmp_path / "pinned", pmesh)
    (pm / "cellZones").write_text("zones")          # (named by number: no two cells may be joined either)
    raw0 = (pm / "points").read_bytes()
    rec = B.mend_non_ortho(tmp_path / "pinned", LIMIT)
    assert rec["faces_over_before"] > 0
    assert rec["faces_over_after"] == rec["faces_over_before"] and not rec["changed"] and rec["points_moved"] == 0
    assert "no free band point" in rec["why"]
    assert rec["left"], rec
    tet_pairs = [e for e in rec["left"] if e["kinds"] == ["tetrahedron", "tetrahedron"]]
    assert tet_pairs
    for e in rec["left"]:
        assert e["why"].startswith("no free point") and e["corners_free"] == 0
        assert "on the join" in e["why"] and len(e["centre_mm"]) == 3
    assert (pm / "points").read_bytes() == raw0


def test_a_face_whose_cells_are_all_held_is_left_and_told_with_free_points_beside_it(tmp_path: Path, monkeypatch):
    P, cells = _tets((0.005, 0.005, 0.005))
    # two tetrahedra under the block: no corner of theirs is free, the block's inner point is one row away
    P = np.vstack([P, (0.003, 0.008, -0.006), (0.005, -0.0197, -0.0955)])
    for t in ((0, 2, 3, 9), (2, 3, 9, 10)):
        cells.append([(t[0], t[1], t[2]), (t[0], t[1], t[3]), (t[0], t[2], t[3]), (t[1], t[2], t[3])])
    _write(tmp_path, _polymesh(P, cells))
    m = CM.read(tmp_path)
    steep = B.face_non_ortho(m, m["points"], CM.volumes_and_centres(m)[1]) > 70
    assert steep.sum() == 1
    from meshpipeline.engines.bodyfit import skew_mend
    looked: list = []

    class Patch(skew_mend.Patch):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            looked.append(self.faces)
    monkeypatch.setattr(skew_mend, "Patch", Patch)
    X, rec = B.mend_points(m, 70.0, faces=steep)
    assert looked and all(np.flatnonzero(steep)[0] in f for f in looked)         # never read where it is not
    assert np.array_equal(X, m["points"]) and rec["faces_over_after"] == 1 and not rec["changed"]
    assert "pinned" in rec["left"][0]["why"]


def _blocks(tmp_path: Path, n: int, join: bool = False) -> dict:
    """n blocks beside each other, no two touching, each with the same bad inner point (held on a joined cell: `join`)."""
    P, cells = np.zeros((0, 3)), []
    for k in range(n):
        p, c = _tets(_OFF_CENTRE)
        c = _merge(c, 4, 5) if join else c
        cells += [[tuple(v + len(P) for v in f) for f in cell] for cell in c]
        P = np.vstack([P, p + (0.02 * k, 0.0, 0.0)])
    _write(tmp_path, _polymesh(P, cells))
    return CM.read(tmp_path)


def test_places_that_do_not_touch_are_squared_side_by_side_to_the_mesh_one_core_makes(tmp_path: Path, monkeypatch):
    from meshpipeline.cad import fork_map as F
    m = _blocks(tmp_path, 7)
    asked: list[int] = []
    monkeypatch.setattr(F, "workers", lambda n, *a, **k: asked.append(n) or 1)
    X1, r1 = B.mend_points(m, LIMIT)
    waves = asked[:]
    monkeypatch.setattr(F, "workers", lambda n, *a, **k: min(n, 3))
    X3, r3 = B.mend_points(m, LIMIT)
    assert max(waves) > 3 and r1["faces_over_after"] == 0 and r1["points_moved"] == 7
    assert np.array_equal(X1, X3) and r1 == r3
    # and each as a block alone: what is squared beside it changes nothing
    one = _blocks(tmp_path / "one", 1)
    X0, _r = B.mend_points(one, LIMIT)
    assert np.allclose(X1[8] - m["points"][8], X0[8] - one["points"][8], atol=1e-12)


def test_the_spots_of_a_wave_share_no_cell_and_every_face_is_in_one(tmp_path: Path):
    m = _blocks(tmp_path, 9)
    no = B.face_non_ortho(m, m["points"], CM.volumes_and_centres(m)[1])
    todo = [int(f) for f in np.flatnonzero(no > LIMIT)]
    reg = B.Region(m, np.asarray(todo), B.RINGS)
    waves = list(B._apart(m, reg, m["points"], todo))
    assert sorted(f for w in waves for s in w for f in s) == sorted(todo)
    for w in waves:
        cells = [set(reg.cells_of_points(reg.points_of_cells(reg.cells_of_faces(np.asarray(s)))).tolist()) for s in w]
        assert all(not (a & b) for i, a in enumerate(cells) for b in cells[:i])


def test_where_fewer_than_half_can_be_cured_it_stops_and_says_what_has_to_change(tmp_path: Path, monkeypatch):
    from meshpipeline.engines.bodyfit import skew_mend
    m = _blocks(tmp_path, 6, join=True)                         # (every inner point held: nothing near may move)
    monkeypatch.setattr(skew_mend, "SHARE_AFTER", 4)
    X, rec = B.mend_points(m, LIMIT)
    g = rec["gave_up"]
    assert np.array_equal(X, m["points"]) and g["squared"] == 0 and g["gone_to"] >= 4 and g["not_tried"] > 0
    assert g["gone_to"] + g["not_tried"] == rec["faces_over_before"]
    said = B.words({**rec, "changed": True, "limit_deg": LIMIT})
    assert f"{g['not_tried']} of them were not tried" in said and "the layers or the wall cells there" in said


def test_the_mesh_is_untouched_when_the_write_fails(bad_case: Path, monkeypatch):
    pm = bad_case / "constant" / "polyMesh"
    raw0 = (pm / "points").read_bytes()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(B.os, "replace", boom)
    rec = B.mend_non_ortho(bad_case, LIMIT)
    assert not rec["changed"] and rec["points_moved"] == 0
    assert "OSError" in rec["why"] and "disk full" in rec["why"]
    assert rec["faces_over_after"] == rec["faces_over_before"] > 0
    assert (pm / "points").read_bytes() == raw0
    assert not list(pm.glob(".points*"))


def test_the_mesh_is_untouched_when_the_read_back_differs(bad_case: Path, monkeypatch):
    pm = bad_case / "constant" / "polyMesh"
    raw0 = (pm / "points").read_bytes()
    monkeypatch.setattr(B, "read_points_bytes", lambda raw: np.zeros((9, 3)))
    rec = B.mend_non_ortho(bad_case, LIMIT)
    assert not rec["changed"] and "read back" in rec["why"]
    assert (pm / "points").read_bytes() == raw0


def test_the_mesh_is_untouched_when_the_measure_fails(bad_case: Path, monkeypatch):
    pm = bad_case / "constant" / "polyMesh"
    raw0 = (pm / "points").read_bytes()

    def boom(*_a, **_k):
        raise MemoryError("no room")

    monkeypatch.setattr(B, "pin_bits", boom)
    rec = B.mend_non_ortho(bad_case, LIMIT)
    assert not rec["changed"] and "MemoryError" in rec["why"]
    assert (pm / "points").read_bytes() == raw0


def test_a_binary_mesh_stays_binary(tmp_path: Path):
    pm = _write(tmp_path / "bin", _polymesh(*_tets(_OFF_CENTRE)), binary=True)
    raw0 = (pm / "points").read_bytes()
    head0 = raw0[: raw0.index(b"9\n(")]
    rec = B.mend_non_ortho(tmp_path / "bin", LIMIT)
    assert rec["changed"] and rec["format"] == "binary" and rec["faces_over_after"] == 0, rec
    raw1 = (pm / "points").read_bytes()
    assert raw1.startswith(head0) and re.search(rb"format\s+binary;", raw1[:2000])
    assert len(raw1) == len(raw0)
    # the cube's corners byte for byte as they were; only the inner point (the last 24 bytes of the list) changed
    s = raw0.index(b"9\n(") + 3
    assert raw1[s:s + 8 * 24] == raw0[s:s + 8 * 24] and raw1[s + 8 * 24:s + 9 * 24] != raw0[s + 8 * 24:s + 9 * 24]
    assert struct.unpack("<3d", raw1[s + 8 * 24:s + 9 * 24]) != tuple(_OFF_CENTRE)
    assert _worst(tmp_path / "bin") <= LIMIT


def test_nothing_past_the_limit_writes_nothing(bad_case: Path):
    pm = bad_case / "constant" / "polyMesh"
    raw0 = (pm / "points").read_bytes()
    rec = B.mend_non_ortho(bad_case, 89.0)
    assert rec["faces_over_before"] == 0 and not rec["changed"] and "why" not in rec
    assert (pm / "points").read_bytes() == raw0


def test_a_case_with_no_mesh_says_why(tmp_path: Path):
    rec = B.mend_non_ortho(tmp_path, 65.0)
    assert not rec["changed"] and "no constant/polyMesh/points" in rec["why"]


#: a thin blade's edge meshed by the hex core, cut out: the 134 cells (tetrahedra, layers, cut cubes) round the points
#: that may move there; corners as x,y,z in ten thousandths of its size, faces as their corners, inner ones first, and their cells
_EDGE_AT = ("-3123,4631,1249 -2434,1088,3591 -1700,-2676,5415 -1617,3815,-1678 -1265,1509,816 -110,2375,1701 "
            "-298,-4658,4128 555,3146,-495 858,5056,-2285 -5,-2877,2619 -36,844,-1700 -78,-757,637 221,-2949,3342 "
            "47,-980,919 337,813,-1027 319,-1185,1295 399,367,-271 825,-1652,2161 667,1577,-1931 619,2631,-3126 1003,449,19 "
            "1308,2045,-1714 1836,3506,-3781 -3166,4482,1110 -2465,938,3448 -1711,-2848,5249 -1630,3633,-1838 "
            "-1323,1451,764 138,2265,1627 -292,-4840,3951 811,3022,-579 1185,4899,-2388 14,-3017,2490 -38,668,-1850 "
            "-115,-846,564 282,-3012,3287 29,-1074,834 395,718,-1107 366,-1272,1220 451,309,-318 999,-1723,2112 "
            "780,1443,-2037 708,2486,-3241 1155,384,-24 1497,1965,-1767 2131,3320,-3907 -3210,4333,971 -2495,787,3306 "
            "-1722,-3020,5082 -1644,3452,-1999 -1382,1394,713 385,2154,1553 -286,-5021,3774 1067,2899,-663 -136,1628,-4247 "
            "1512,4741,-2491 32,-3156,2361 -40,493,-2001 -152,-936,490 344,-3075,3233 10,-1167,748 453,623,-1188 "
            "413,-1359,1145 1087,-2762,3016 502,250,-366 1172,-1795,2063 893,1309,-2143 798,2342,-3356 1306,319,-66 "
            "1685,1886,-1821 2425,3135,-4034 9287,2867,-3061 5807,-314,4348 3820,-6408,313 -7150,1187,-705 1115,59,-9982 "
            "2529,-923,-2305 -987,-3615,-257 -7773,-8047,4074 -2336,-8097,1197 -10000,-7871,-4066 -1363,-4664,-5818 "
            "5506,-3100,-5303 ")
_EDGE_FACES = ("74-57-50 74-50-49 49-50-57 76-64-58 76-58-61 76-61-64 61-58-64 77-50-74 57-77-74 57-50-77 77-48-79 77-78-48 "
               "77-79-78 74-46-50 74-50-47 50-46-47 50-49-46 77-79-73 77-81-79 77-73-81 77-60-62 77-56-60 77-62-56 56-62-60 "
               "77-60-76 62-76-60 77-76-62 77-58-76 76-58-60 77-60-58 71-53-69 71-69-55 55-69-53 77-76-82 76-73-82 77-73-76 "
               "77-82-73 73-56-63 73-52-56 63-56-52 69-72-53 71-72-69 81-76-82 77-81-82 77-76-81 76-81-75 76-75-54 76-54-81 "
               "72-68-69 72-53-68 69-68-53 65-56-62 65-59-56 59-62-56 65-62-59 72-65-68 72-68-51 51-68-65 58-76-57 77-57-76 "
               "77-58-57 50-60-77 50-77-56 50-56-60 77-52-79 77-48-52 76-82-75 74-77-78 74-48-77 76-69-70 76-70-71 76-71-69 "
               "71-70-69 80-77-78 74-77-80 77-62-65 77-65-56 77-79-80 76-68-72 76-65-68 76-72-65 67-66-76 57-67-76 57-76-66 "
               "76-69-66 76-67-69 69-67-66 67-76-54 57-54-76 76-66-61 76-61-57 61-66-57 64-76-68 69-68-76 64-69-76 64-68-69 "
               "61-76-69 61-69-66 76-60-64 76-68-60 64-60-68 74-47-77 77-47-48 77-52-73 64-58-60 63-65-56 73-56-65 77-52-56 "
               "77-56-73 58-61-57 76-68-62 62-68-60 77-50-58 58-50-60 76-70-54 75-70-76 73-71-76 71-82-76 77-50-47 76-67-70 "
               "69-70-67 71-76-72 73-72-76 63-56-59 56-52-59 77-81-80 74-77-81 77-65-76 73-76-65 77-73-65 76-70-82 76-69-72 "
               "68-51-53 64-69-61 47-77-56 47-56-50 77-56-48 56-47-48 65-76-62 76-57-81 65-68-62 77-57-81 70-69-55 52-56-48 "
               "58-57-50 20-17-40-43 17-15-38-40 15-20-43-38 43-40-38 21-22-45-44 8-21-44-31 44-45-31 20-5-28-43 40-43-28 "
               "20-7-30-43 43-30-28 9-6-29-32 2-9-32-25 29-25-32 20-21-44-43 21-7-30-44 43-44-30 15-12-35-38 12-9-32-35 "
               "9-15-38-32 35-32-38 9-1-24-32 1-4-27-24 4-9-32-27 32-24-27 38-40-35 32-35-29 20-16-39-43 16-21-44-39 "
               "44-43-39 10-4-27-33 4-3-26-27 33-27-26 21-19-42-44 44-42-45 10-11-34-33 11-4-27-34 34-27-33 44-31-30 "
               "25-24-32 0-4-27-23 27-24-23 27-23-26 9-13-36-32 13-15-38-36 36-38-32 11-16-39-34 13-11-34-36 16-13-36-39 "
               "34-39-36 14-11-34-37 10-14-37-33 34-33-37 14-16-39-37 34-37-39 21-18-41-44 41-42-44 18-14-37-41 33-41-37 "
               "4-13-36-27 32-27-36 27-34-36 20-13-36-43 39-43-36 43-38-36 21-14-37-44 41-44-37 44-39-37 43-40-65-68 "
               "40-38-62-65 38-43-68-62 44-45-70-69 31-44-69-55 43-28-51-68 43-30-53-68 32-29-52-56 25-32-56-48 43-44-69-68 "
               "44-30-53-69 38-35-59-62 35-32-56-59 32-38-62-56 32-24-47-56 24-27-50-47 27-32-56-50 43-39-64-68 39-44-69-64 "
               "33-27-50-57 27-26-49-50 44-42-67-69 33-34-58-57 34-27-50-58 23-27-50-46 32-36-60-56 36-38-62-60 34-39-64-58 "
               "36-34-58-60 39-36-60-64 37-34-58-61 33-37-61-57 37-39-64-61 44-41-66-69 41-37-61-66 27-36-60-50 43-36-60-68 "
               "44-37-61-69 72-73-71 74-49-57 75-54-70 78-79-48 47-46-74 80-78-74 74-46-49 73-79-81 51-65-72 53-72-71 "
               "71-55-53 75-81-54 78-48-74 54-67-70 73-63-52 81-80-74 73-52-79 79-52-48 70-55-71 80-79-78 57-54-81 80-81-79 "
               "57-66-67 57-67-54 74-48-47 65-63-73 65-73-72 59-52-63 73-82-71 57-81-74 70-71-82 72-53-51 65-59-63 75-70-82 "
               "15-17-20 8-22-21 5-20-17 5-7-20 9-2-6 7-21-20 15-9-12 4-1-9 12-17-15 6-12-9 16-20-21 3-4-10 22-19-21 "
               "10-4-11 7-8-21 9-1-2 0-1-4 3-0-4 9-15-13 13-16-11 14-10-11 16-14-11 21-19-18 14-18-10 13-4-9 13-11-4 "
               "13-20-16 13-15-20 14-21-18 14-16-21 40-28-5-17 22-8-31-45 33-26-3-10 29-35-12-6 7-5-28-30 6-2-25-29 "
               "24-25-2-1 45-42-19-22 35-40-17-12 26-23-0-3 23-24-1-0 30-31-8-7 18-19-42-41 41-33-10-18 65-51-28-40 "
               "45-31-55-70 57-49-26-33 52-59-35-29 30-28-51-53 29-25-48-52 47-48-25-24 70-67-42-45 59-65-40-35 49-46-23-26 "
               "46-47-24-23 53-55-31-30 41-42-67-66 66-57-33-41 81-75-82 82-73-81 ")
_EDGE_OWNER = ("0 0 0 1 1 1 1 2 2 2 3 3 3 4 4 4 5 6 6 6 7 7 7 7 8 8 8 9 9 9 10 10 10 11 11 11 11 12 12 12 13 13 14 14 14 15 "
               "15 15 16 16 16 17 17 17 17 18 18 18 19 19 19 20 20 20 21 21 22 23 23 24 24 24 24 25 25 26 26 27 28 28 28 29 "
               "29 29 30 30 30 31 31 32 32 32 33 33 33 33 34 34 35 35 35 36 36 37 38 39 39 40 40 41 42 42 43 43 44 44 45 45 "
               "46 47 47 48 48 49 49 50 51 52 52 52 53 54 55 57 60 60 62 62 63 64 65 66 69 70 73 74 74 74 74 75 75 75 76 76 "
               "77 77 78 78 78 79 79 79 80 80 80 80 81 81 81 81 82 83 84 84 84 85 85 85 86 86 87 87 87 88 89 90 90 91 92 92 "
               "92 93 93 93 93 94 94 94 95 95 96 96 97 97 98 98 99 100 100 101 102 102 103 104 104 104 105 105 106 107 108 "
               "108 109 109 110 110 110 111 111 111 114 114 115 115 116 117 117 120 122 122 123 123 123 124 124 125 126 127 "
               "128 130 132 48 0 44 3 4 25 5 6 18 13 10 15 23 56 12 51 37 21 69 27 64 50 29 31 36 39 68 49 45 71 53 55 59 "
               "61 74 75 76 77 78 79 80 81 82 83 84 85 86 87 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 103 76 75 85 "
               "83 77 78 89 86 82 91 90 88 96 97 106 105 115 113 107 108 119 116 112 121 120 118 126 127 22 58 ")
_EDGE_NEIGHBOUR = ("2 5 115 38 41 57 125 46 71 73 21 23 27 5 46 120 121 37 50 58 8 20 26 122 9 42 63 19 38 43 13 69 118 14 "
                   "45 52 58 39 40 49 16 67 22 58 66 22 44 64 54 55 109 26 59 110 112 28 55 106 41 66 73 43 60 128 37 70 61 "
                   "25 36 47 53 67 69 27 51 63 72 50 54 65 68 30 31 32 34 47 126 56 64 34 41 127 35 54 57 114 57 132 38 42 "
                   "130 46 62 40 123 59 72 70 72 124 65 131 73 129 56 61 48 53 60 56 116 67 68 59 113 51 71 63 68 72 61 67 "
                   "107 133 62 111 70 119 65 66 104 71 105 108 117 76 82 101 104 86 88 105 77 106 79 107 83 89 108 84 88 "
                   "109 82 83 92 110 89 90 98 111 112 113 100 103 114 87 91 115 96 116 94 99 117 118 119 91 120 121 98 101 "
                   "122 95 99 100 123 95 97 124 103 125 102 126 102 127 99 128 129 101 130 131 103 132 133 106 112 131 116 "
                   "118 107 109 113 119 114 118 112 113 122 119 120 128 130 133 117 121 126 124 129 121 128 131 125 129 130 "
                   "125 127 133 132 132 129 131 133 ")


def _edge() -> dict:
    faces = [[int(v) for v in f.split("-")] for f in _EDGE_FACES.split()]
    size = np.array([len(f) for f in faces])
    m = {"points": np.array([[int(v) for v in p.split(",")] for p in _EDGE_AT.split()]) * 1e-7, "verts": np.concatenate(faces),
         "size": size, "start": np.cumsum(size) - size, "owner": np.array(_EDGE_OWNER.split(), int),
         "neighbour": np.array(_EDGE_NEIGHBOUR.split(), int)}
    return {**m, "n_cells": int(max(m["owner"].max(), m["neighbour"].max())) + 1}


def _figures(m: dict, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(every face's angle, 0 on the outside; its skewness), as checkMesh measures them."""
    cc = CM.volumes_and_centres({**m, "points": X})[1]
    no = np.zeros(len(m["size"]))
    no[:len(m["neighbour"])] = B.face_non_ortho(m, X, cc)
    return no, CM.face_skewness({**m, "points": X}, cc)


def test_an_angle_is_not_bought_with_a_skewness_a_hair_under_its_line():
    m = _edge()
    (no0, sk0), (X, rec) = _figures(m, m["points"]), B.mend_points(m, 70.0)
    no1, sk1 = _figures(m, X)
    assert (no1 > 70).sum() < (no0 > 70).sum() and rec["points_moved"], "the case has nothing to trade"
    # (as many faces came under 70 degrees with the most skewed one at 3.87, from 3.48, before the two were held against each other)
    assert sk1.max() <= sk0.max(), (sk0.max(), sk1.max())
    past0, past1 = (B._past(no, sk, 70.0) for no, sk in ((no0, sk0), (no1, sk1)))
    assert np.sum(past1 ** 2) < np.sum(past0 ** 2)
    # and both of its figures are told, before and after
    said = B.words({**rec, "skew_max_changed_before": round(float(sk0.max()), 4), "skew_max_changed_after": round(float(sk1.max()), 4)})
    assert "skewness" in said and f"{sk0.max():.2f} before, {sk1.max():.2f} after" in said, said


def test_the_two_figures_are_counted_past_the_aims_of_the_steps_that_mend_them():
    past = B._past(np.array([60.0, 69.5, 77.0, 60.0, 77.0]), np.array([1.0, 3.0, 1.0, 3.8, 3.2]), 70.0)
    assert past[:2].max() == pytest.approx(0) and past[2:].tolist() == pytest.approx([7.5 / 70, 0.2, 7.5 / 70])
