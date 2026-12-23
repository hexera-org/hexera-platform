# Responsibility: Verify what is done about the faces OpenFOAM's check flags in a finished snappyHexMesh mesh: the stage
#   they came from, closing them wider only while that leaves fewer, the mesh untouched when it does not; and that the wall
#   faces short of layers are read from snappyHexMesh's own count.
# Boundaries: OpenFOAM's tools are not run: a stand-in writes the files they would.
from __future__ import annotations

import json

import pytest

from meshpipeline.engines.snappy import stages as ST
from meshpipeline.engines.snappy.parallel_stages import REQUIRED_POLYMESH

HEAD = b"FoamFile { version 2.0; format %s; class x; }\n"


def _set(poly, name, n):
    (poly / "sets").mkdir(exist_ok=True)
    (poly / "sets" / name).write_bytes(HEAD % b"ascii" + f"{n}\n(\n".encode() + b"\n".join(b"%d" % k for k in range(n)) + b"\n)\n")


def _case(tmp_path, points=((0, 0, 0), (1, 0, 0), (1, 1, 0))):
    poly = tmp_path / "constant" / "polyMesh"
    poly.mkdir(parents=True)
    (tmp_path / "system").mkdir()
    _points(poly, points)
    return poly


def _points(poly, points):
    (poly / "points").write_bytes(HEAD % b"ascii" + f"{len(points)}\n(\n".encode()
                                  + b"\n".join(b"(%g %g %g)" % tuple(p) for p in points) + b"\n)\n")


def _tools(poly, left):
    """OpenFOAM's tools standing in: each closing leaves the next count of `left` flagged faces."""
    ran, left = [], list(left)

    def sh(cmd, log):
        ran.append(cmd.split()[0])
        if ran[-1] == "collapseEdges":
            system = poly.parents[1] / "system"
            assert "toClose" in (system / "topoSetDict").read_text()
            assert "maxNonOrtho 77.5;" in (system / "collapseDict").read_text()      # (none worse than the mesh has)
            _points(poly, [(0, 0, 0), (1, 0, 0), (1, 1 - 1e-3 * len(ran), 0)])
        if ran[-1] == "checkMesh":
            _set(poly, "skewFaces", left.pop(0))
        return ""                                                        # (why it stopped: it did its work)
    return sh, ran


def test_the_flagged_faces_are_closed_wider_until_none_is_left(tmp_path):
    poly = _case(tmp_path)
    _set(poly, "skewFaces", 5)
    _set(poly, "wrongOrientedFaces", 2)
    (tmp_path / "mesh_quality.json").write_text(json.dumps({"max_non_ortho": 77.5}))
    sh, ran = _tools(poly, [1, 0])
    got = ST.close_faces(tmp_path, sh)
    assert ran == ["topoSet", "collapseEdges", "checkMesh"] * 2
    assert got["flagged"] == 7 and got["left"] == 0 and got["points_moved"] == 1 and got["farthest_mm"] > 0
    assert json.loads((tmp_path / ST.CLOSED).read_text()) == got
    assert not (tmp_path / "system" / "collapseDict").exists()          # (the delivered case is as it was written)


def test_a_closing_that_leaves_no_fewer_is_undone(tmp_path):
    poly = _case(tmp_path)
    before = (poly / "points").read_bytes()
    _set(poly, "skewFaces", 3)
    (tmp_path / "mesh_quality.json").write_text(json.dumps({"max_non_ortho": 77.5}))
    sh, ran = _tools(poly, [3, 4])
    got = ST.close_faces(tmp_path, sh)
    assert got["left"] == 3 and got["points_moved"] == 0 and (poly / "points").read_bytes() == before
    assert ran.count("collapseEdges") == 2                               # (once wider, then no more of the same)


def test_a_finished_mesh_put_back_is_this_runs_own(tmp_path):
    import time

    from meshpipeline.engines.snappy.parallel_stages import polymesh_complete
    old = _case(tmp_path / "b1")
    for n in REQUIRED_POLYMESH:
        (old / n).write_text("x")
    ws = tmp_path / "b2"
    (ws / "system").mkdir(parents=True)
    ST.keep_finished(tmp_path / "b1", ws)
    started = time.time()
    assert ST.finished_back(ws) and polymesh_complete(ws, since=started)[0]
    assert not ST.finished_back(ws)


def test_nothing_flagged_is_nothing_done(tmp_path):
    poly = _case(tmp_path)
    sh, ran = _tools(poly, [0])
    assert ST.close_faces(tmp_path, sh) == {"flagged": 0, "left": 0, "points_moved": 0, "farthest_mm": 0.0,
                                              "non_ortho": [0.0, 0.0]}
    assert ran == ["checkMesh"]


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(("said", "fatal", "skewed", "want"), [
    ("***Max skewness = 17.5, 3 highly skew faces detected", False, 7, ("layered", 3)),
    ("***Max skewness = 17.5, 3 highly skew faces detected", False, 3, ("snapped", 3)),
    ("***Max skewness = 17.5, 3 highly skew faces detected", True, 7, ("layered", 3)),
    ("***Error in face pyramids: 2 faces are incorrectly oriented.", True, 0, ("snapped", 0)),
    ("Mesh OK.", False, 2, ("layered", 0))])
def test_the_stage_the_faults_came_from(tmp_path, said, fatal, skewed, want, packed):
    (tmp_path / "system").mkdir()
    (tmp_path / "processor0" / "constant" / "polyMesh").mkdir(parents=True)
    for n in REQUIRED_POLYMESH:
        (tmp_path / "processor0" / "constant" / "polyMesh" / n).write_text("x")
    ST.hold_current(tmp_path, "snapped")
    if packed:                                                           # (a run that went on from the snapped mesh)
        ST.pack(tmp_path, ranks=1)

    def sh(cmd, log):
        assert "checkMesh" in cmd
        (tmp_path / log).write_text(said)
        return True
    assert ST.at_fault(tmp_path, sh, fatal=fatal, skewed=skewed, last="layered") == want
