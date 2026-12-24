"""A built flow mesh changed in place (engines/polymesh_edit) and read as one, by its lists or in binary: each held against
the same thing done one face at a time."""
from __future__ import annotations

import re

import numpy as np
import pytest
from tests.unit.engines import flow_mesh

from meshpipeline.engines import cfd_cell_measures as CM
from meshpipeline.engines import polymesh_edit as PE
from meshpipeline.engines.polymesh_surface import read_boundary_patches

LISTS = ("points", "faces", "owner", "neighbour")


@pytest.fixture
def pm(tmp_path):
    return flow_mesh.write(tmp_path / "case") / "constant" / "polyMesh"


def _corners(m: dict) -> list[list[int]]:
    return [m["verts"][a:a + n].tolist() for a, n in zip(m["start"], m["size"], strict=True)]


def _cells(m: dict) -> list[set]:
    """Each cell as its faces, each face as where its corners are: what the cell is, whatever its numbers."""
    out: list[set] = [set() for _ in range(m["n_cells"])]
    for f, c in enumerate(_corners(m)):
        face = frozenset(tuple(p) for p in m["points"][c].tolist())
        out[m["owner"][f]].add(face)
        if f < len(m["neighbour"]):
            out[m["neighbour"][f]].add(face)
    return out


def _outward(m: dict, f: int) -> float:
    """How far a boundary face looks out of its own cell."""
    c = m["points"][_corners(m)[f]]
    normal = sum(np.cross(c[i] - c[0], c[i + 1] - c[0]) for i in range(1, len(c) - 1))
    mine = np.unique(np.concatenate([_corners(m)[g] for g in range(len(m["owner"])) if m["owner"][g] == m["owner"][f]
                                     or (g < len(m["neighbour"]) and m["neighbour"][g] == m["owner"][f])]))
    return float(normal @ (c.mean(axis=0) - m["points"][mine].mean(axis=0)))


@pytest.mark.parametrize("gone", [[0], [1, 3], [4], list(range(5, 17))])
def test_cells_taken_out_leave_the_others_as_they_were(pm, gone):
    before, patches = CM.read_polymesh(pm), read_boundary_patches(pm)
    was, lines = _cells(before), set((pm / "points").read_text().split("\n"))
    keep = np.ones(before["n_cells"], bool)
    keep[gone] = False
    came = PE.cut(pm, before, keep, "frame:016%16")
    m = CM.read_polymesh(pm)
    assert m is not None and m["n_cells"] == int(keep.sum())
    assert _cells(m) == [was[c] for c in np.flatnonzero(keep)] and came["cells"].tolist() == np.flatnonzero(keep).tolist()
    assert set((pm / "points").read_text().split("\n")) <= lines | {str(len(m["points"]))}, "a kept point keeps its text"
    assert len(np.unique(m["verts"])) == len(m["points"]), "no point is left over"
    # the patches one after another behind the inner faces, the opened faces at the end of theirs, looking out
    at, opened = len(m["neighbour"]), sum(int(keep[[before["owner"][i], before["neighbour"][i]]].sum() == 1)
                                          for i in range(len(before["neighbour"])))
    for p, q in zip(patches, read_boundary_patches(pm), strict=True):
        own = before["owner"][p["start_face"]:p["start_face"] + p["n_faces"]]
        more = opened if p["name"] == "frame:016%16" else 0
        assert (q["name"], q["type"], q["start_face"], q["n_faces"]) == (p["name"], p["type"], at, int(keep[own].sum()) + more)
        at += q["n_faces"]
    assert at == len(m["owner"]) and all(_outward(m, f) > 0 for f in range(len(m["neighbour"]), at))
    c = CM.counts_of(pm)
    assert (c["cells"], c["faces"], c["internal"], c["points"]) == (m["n_cells"], at, len(m["neighbour"]), len(m["points"]))


def test_a_mesh_with_zones_is_left_to_openfoam(pm):
    zones = pm / "cellZones"
    zones.write_text(flow_mesh.HEAD.format(cls="regIOobject", obj="cellZones", note="") + "0\n(\n)\n")
    m = CM.read_polymesh(pm)
    keep = np.arange(m["n_cells"]) > 0
    zones.write_text(flow_mesh.HEAD.format(cls="regIOobject", obj="cellZones", note="")
                     + "1\n(\nrotor\n{\n    type cellZone;\n    cellLabels List<label> 1(3);\n}\n)\n")
    held = {n: (pm / n).read_bytes() for n in LISTS}
    assert PE.cut(pm, m, keep, "far") is None
    assert {n: (pm / n).read_bytes() for n in LISTS} == held
    zones.write_text(flow_mesh.HEAD.format(cls="regIOobject", obj="cellZones", note="") + "0\n(\n)\n")
    assert PE.cut(pm, m, keep, "far") is not None, "an empty zone file says nothing of any cell"


def test_only_the_points_moved_change(pm):
    m = CM.read_polymesh(pm)
    before = (pm / "points").read_text().split("\n")
    moved = np.zeros(len(m["points"]), bool)
    moved[[0, 7, len(moved) - 1]] = True
    X = m["points"] + 0.001
    PE.move_points(pm, X, moved, 17)
    after = (pm / "points").read_text().split("\n")
    assert len(after) == len(before) and sum(a != b for a, b in zip(after, before, strict=True)) == 3
    assert np.array_equal(CM.read_polymesh(pm)["points"], np.where(moved[:, None], X, m["points"]))


def test_a_patch_s_faces_are_put_in_order_with_their_cells(pm):
    patch = next(p for p in read_boundary_patches(pm) if p["name"] == "far")
    a, n = patch["start_face"], patch["n_faces"]
    m, order = CM.read_polymesh(pm), np.random.default_rng(3).permutation(n)
    text = {k: (pm / k).read_text() for k in LISTS}
    PE.put_in_order(pm, a, order)
    now, was = CM.read_polymesh(pm), _corners(m)
    assert _corners(now) == [*was[:a], *(was[a + i] for i in order), *was[a + n:]]
    assert now["owner"].tolist() == [*m["owner"][:a], *m["owner"][a:a + n][order], *m["owner"][a + n:]]
    assert sorted((pm / "faces").read_text()) == sorted(text["faces"]) and (pm / "points").read_text() == text["points"]
    PE.put_in_order(pm, a, np.argsort(order))
    assert {k: (pm / k).read_text() for k in LISTS} == text, "and back: not a byte is lost"
    for k in ("faces", "owner"):                          # (a list closed on its last entry's own line is one too)
        (pm / k).write_text(text[k].rstrip()[:-1].rstrip() + ")\n")
    PE.put_in_order(pm, a, order)
    PE.put_in_order(pm, a, np.argsort(order))
    assert {k: (pm / k).read_text() for k in LISTS} == text


def test_nothing_is_written_when_the_two_lists_do_not_agree(pm):
    held = (pm / "faces").read_bytes()
    text = (pm / "owner").read_text()
    n = int(re.search(r"\n(\d+)\n\(", text).group(1))
    (pm / "owner").write_text(text.replace(f"\n{n}\n(", f"\n{n + 1}\n("))
    with pytest.raises(ValueError, match="not a line each"):
        PE.put_in_order(pm, n - 2, np.array([1, 0]))
    assert (pm / "faces").read_bytes() == held


# #
# reading
# #

def test_a_binary_copy_reads_as_the_text(pm, tmp_path):
    from meshpipeline.engines.binary_twin import write_binary
    m = CM.read_polymesh(pm)
    (tmp_path / "bin").mkdir()
    write_binary(m, tmp_path / "bin")
    assert CM._is_binary(tmp_path / "bin" / "faces")
    b = CM.read_polymesh(tmp_path / "bin")
    assert set(b) == set(m)
    for k, v in m.items():
        assert np.array_equal(b[k], v), k


@pytest.mark.parametrize("name", LISTS)
def test_a_list_is_read_without_the_others(pm, name):
    m = CM.read_polymesh(pm)
    for other in set(LISTS) - {name}:
        (pm / other).unlink()
    got = CM.lists_of(pm, name)
    assert set(got) == ({"verts", "start", "size"} if name == "faces" else {name})
    for k, v in got.items():
        assert np.array_equal(v, m[k]), k
    assert CM.read_polymesh(pm) is None and CM.lists_of(pm, *LISTS) is None
    with CM.read_once():
        assert np.array_equal(next(iter(CM.lists_of(pm, name).values())), next(iter(got.values())))


def test_while_one_read_is_held_every_reader_gets_it(pm, monkeypatch):
    read, seen = CM._read, []
    monkeypatch.setattr(CM, "_read", lambda p: (seen.append(p), read(p))[1])
    with CM.read_once():
        m = CM.read_polymesh(pm)
        assert CM.lists_of(pm, "points") is m and CM.read_polymesh(pm) is m and len(seen) == 1
        with pytest.raises(ValueError):
            m["points"][0] = 0                          # (what every reader shares, none may change)
        PE.move_points(pm, m["points"] + 1.0, np.arange(len(m["points"])) == 0, 12)
        assert CM.read_polymesh(pm) is not m and len(seen) == 2, "a changed file is read again"
    CM.read_polymesh(pm)
    CM.read_polymesh(pm)
    assert len(seen) == 4, "and nothing is held once it is closed"


@pytest.mark.parametrize("only", [("skewness",), ("non_orthogonality",), ("non_orthogonality", "skewness")])
def test_the_figures_asked_for_are_those_of_the_whole_measure(pm, only):
    m = CM.read_polymesh(pm)
    whole, some = CM._measure(m), CM._measure(m, only=only)
    assert set(some) == {"n_cells", *only}
    for k in only:
        assert np.array_equal(some[k], whole[k]), k


# #
# arrays kept
# #

def test_arrays_are_kept_as_numpy_reads_them(tmp_path, monkeypatch):
    from meshpipeline.engines import array_zip as Z
    monkeypatch.setattr(Z, "BLOCK", 7)
    g = np.random.default_rng(1)
    arrays = {"cells": g.random(100), "ids": np.arange(20, dtype=np.int32), "wide": g.random((9, 3)),
              "turned": np.asfortranarray(g.random((5, 4))), "part": g.random((10, 4))[::2, 1:3], "on": np.array([True, False]),
              "none": np.zeros((0, 3)), "one": np.float32(2.5), "words": np.array(["a", "long"])}
    Z.save(tmp_path / "a.npz", arrays)
    with np.load(tmp_path / "a.npz") as got:
        assert sorted(got.files) == sorted(arrays)
        for k, v in arrays.items():
            assert got[k].dtype == np.asarray(v).dtype and got[k].shape == np.shape(v) and np.array_equal(got[k], v), k
    first = (tmp_path / "a.npz").read_bytes()
    Z.save(tmp_path / "a.npz", arrays)
    assert (tmp_path / "a.npz").read_bytes() == first, "the same arrays give the same file"
    with pytest.raises(ValueError, match="objects"):
        Z.save(tmp_path / "b.npz", {"x": np.array([{}], dtype=object)})
