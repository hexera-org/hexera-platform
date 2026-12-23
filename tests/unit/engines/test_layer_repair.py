# Responsibility: Verify the LOCAL layer repair - a pass whose prism layers folded loses its layers
# only round the spots checkMesh located, never across whole classifier classes - and the layer
# controls every snappy case is authored with.
# Boundaries: the policy, the located evidence and the dict this system authors; the mesher's own
# response is measured in the lab (production image), not here.
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meshpipeline.engines import fatal_places as WHERE
from meshpipeline.engines.snappy import snappy_runner as R
from meshpipeline.sandbox.safe_exec import StalledExpired

# base_cell 1/24, level 2 -> intended wall cell 1/96 ~ 0.0104 m
REC = {"base_cell": 1.0 / 24, "surface_level": (2, 2), "afford_level": 3,
       "feature_level": 3, "feature_level_true": 3, "budget_capped": False,
       "distance_bands": [(0.0625, 2), (0.25, 1)], "resolve_feature_angle": 35.0,
       "min_feature": 0.001, "surface_area": 1.0, "cells_across_min_feature": 8}
STRATEGY = {"n_layers": 3, "last_layer_rel": 0.35, "max_cells": 2_000_000}
H = (1.0 / 24) / 4
ANALYSIS = {"bbox_min": [0.0, 0.0, 0.0], "bbox_max": [1.0, 1.0, 1.0],
            "extent": [1.0, 1.0, 1.0], "diag": 1.7320508, "L": 1.0,
            "surface_area": 6.0, "min_feature": 0.05, "curvature_hi": 0.05}


def plate(n=20, size=1.0, z=0.0):
    """A flat square of 2*n*n triangles in the z plane, as prepare_surface hands them over."""
    tris = []
    s = size / n
    for i in range(n):
        for j in range(n):
            a, b = (i * s, j * s, z), ((i + 1) * s, j * s, z)
            c, d = ((i + 1) * s, (j + 1) * s, z), (i * s, (j + 1) * s, z)
            tris += [[a, b, c], [a, c, d]]
    return tris


# -- every case: the layer controls ----------------------------------------------------------


def test_every_snappy_case_asks_snappy_to_try_every_layer_point(tmp_path):
    (tmp_path / "system").mkdir()
    R.render_snappy_case(tmp_path, surface_name="body", feature_file="body.eMesh",
                         analysis=ANALYSIS, recommendation=REC, domain_min=[-4.0, -3.0, -3.0],
                         domain_max=[7.0, 4.0, 4.0], strategy=STRATEGY)
    d = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    assert f"layerTerminationAngle {R.LAYER_TERMINATION_ANGLE};" in d
    assert R.LAYER_TERMINATION_ANGLE == -180
    assert "nBufferCellsNoExtrude 0;" in d and "featureAngle 130;" in d


def _quality_block(d: str) -> tuple[str, str]:
    q = d[d.index("meshQualityControls"):]
    return q[:q.index("relaxed")], q[q.index("relaxed"):]


def test_balanced_keeps_the_tet_check_for_the_snap_and_relaxes_it_for_layers_only(tmp_path):
    (tmp_path / "system").mkdir()
    R.render_snappy_case(tmp_path, surface_name="body", feature_file="body.eMesh",
                         analysis=ANALYSIS, recommendation=REC, domain_min=[-4.0, -3.0, -3.0],
                         domain_max=[7.0, 4.0, 4.0], strategy=STRATEGY)
    d = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    main, relaxed = _quality_block(d)
    # the snap reads the main set: inverted cells are refused there
    assert "minTetQuality 1e-13;" in main
    # the layer stage reads the relaxed set from its first iteration, tet check off there only
    assert "nRelaxedIter 0;" in d and "minTetQuality -1e30;" in relaxed
    # the snap keeps 65; the layer stage sits just under the limit the verdict judges the mesh by (VER-2, 70)
    assert "maxNonOrtho 65;" in main and "maxNonOrtho 68;" in relaxed
    from meshpipeline.engines.verdict_limits import PRODUCTION_LIMITS
    limit = next(lim for lim in PRODUCTION_LIMITS if lim.key == "max_non_ortho" and "snappy" in lim.engines)
    assert R.LAYER_MAX_NON_ORTHO == limit.limit - R.LAYER_NON_ORTHO_MARGIN


def test_strict_is_unchanged(tmp_path):
    (tmp_path / "system").mkdir()
    R.render_snappy_case(tmp_path, surface_name="body", feature_file="body.eMesh",
                         analysis=ANALYSIS, recommendation=REC, domain_min=[-4.0, -3.0, -3.0],
                         domain_max=[7.0, 4.0, 4.0], strategy={**STRATEGY, "quality": "strict"})
    d = (tmp_path / "system" / "snappyHexMeshDict").read_text()
    main, relaxed = _quality_block(d)
    assert "minTetQuality 1e-13;" in main and "minTetQuality" not in relaxed
    assert "nRelaxedIter 6;" in d and "maxThicknessToMedialRatio 0.3;" in d


# -- where the mesh is invalid ------------------------------------------------------------------


def test_obj_face_centres_reads_writemeshobj_output():
    text = ("v 4.62182 0.775399 0.748599\nv 4.62181 0.775306 0.746923\n"
            "v 4.61535 0.775646 0.749095\nv 4.61591 0.774761 0.742294\nf 1 2 3 4 1\n")
    (c,) = WHERE._obj_face_centres(text)
    assert c == pytest.approx([4.6187225, 0.775278, 0.74672775])
    # a file of bare vertices (no face records) still places the spot
    assert WHERE._obj_face_centres("v 1 2 3\n") == [[1.0, 2.0, 3.0]]
    assert WHERE._obj_face_centres("") == []


def test_checkmeshs_sets_are_turned_into_places(tmp_path, monkeypatch):
    sets = tmp_path / "constant" / "polyMesh" / "sets"
    sets.mkdir(parents=True)
    (sets / "wrongOrientedFaces").write_text("1\n(\n7\n)\n")
    calls = []

    def fake_run(cmd, cwd, **kw):
        calls.append(cmd[-1])
        (tmp_path / "meshPoints_constant_wrongOrientedFaces.obj").write_text(
            "v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4 1\n")

    monkeypatch.setattr(WHERE, "run_guarded", fake_run)
    turned = [("faceSet", "wrongOrientedFaces")]
    assert WHERE.places_of(tmp_path, turned) == ([[0.5, 0.5, 0.0]], "")
    assert len(calls) == 1 and "writeMeshObj -constant -faceSet " in calls[0]
    assert not list(tmp_path.glob("*.obj")), "the tool's output is cleaned up"
    assert [p.name for p in sets.iterdir()] == ["wrongOrientedFaces"], "and so is the set it was asked with"
    # no set written -> nothing located, nothing run
    (sets / "wrongOrientedFaces").unlink()
    assert WHERE.places_of(tmp_path, turned) == ([], "") and len(calls) == 1


def test_every_fatal_place_is_given(tmp_path, monkeypatch):
    sets = tmp_path / "constant" / "polyMesh" / "sets"
    sets.mkdir(parents=True)
    (sets / "zeroVolumeCells").write_text("5000\n(\n" + "\n".join(map(str, range(5000))) + "\n)\n")
    (sets / "zeroAreaFaces").write_text("2(7 8)")
    asked = []

    def fake_run(cmd, cwd, **kw):
        labels = WHERE.labels_of(sets / cmd[-1].split()[-1])
        asked.append((cmd[-1].split()[-2], len(labels)))
        (tmp_path / "places.obj").write_text("".join(f"v {i} {len(asked)} 0\n" for i in labels))

    monkeypatch.setattr(WHERE, "run_guarded", fake_run)
    assert len(WHERE.places_of(tmp_path, list(WHERE.LOCATED.values()))[0]) == 5002
    assert sorted(asked) == [("-cellSet", 5000), ("-faceSet", 2)]
    q = {"fatal": ["negative-volume cells", "zero-area faces", "unused points"]}
    WHERE.tell(q, tmp_path)
    assert q["fatal_counts"] == {"negative-volume cells": 5000, "zero-area faces": 2} and q["fatal_count"] == 5002
    assert len(q["fatal_points"]) == 5002 and q["fatal_unplaced"] == {"unused points": WHERE.NOT_WRITTEN}
    assert WHERE.unplaced_words(q) == "the mesh also has unused points with no place known: checkMesh wrote no list of them"


@pytest.mark.parametrize("ends, why", [
    (SimpleNamespace(returncode=-11, stdout="Reading mesh\n", stderr=""), "it was killed (SIGSEGV); the last it wrote: Reading mesh"),
    (SimpleNamespace(returncode=0, stdout="", stderr=""), "it ended with exit code 0; it wrote nothing"),
    (StalledExpired(["writeMeshObj"], None, silence_s=900.0, ran_s=1000.0), "it gave no sign of life for 15 min, so it was stopped")])
def test_a_place_that_could_not_be_worked_out_is_told_with_its_fault_and_why(tmp_path, monkeypatch, ends, why):
    sets = tmp_path / "constant" / "polyMesh" / "sets"
    sets.mkdir(parents=True)
    (sets / "nonClosedCells").write_text("3(1 2 3)")
    (sets / "wrongOrientedFaces").write_text("no list here")

    def fake_run(cmd, cwd, **kw):
        if isinstance(ends, Exception):
            raise ends
        return ends

    monkeypatch.setattr(WHERE, "run_guarded", fake_run)
    q = {"fatal": ["open cells", "incorrectly oriented faces"]}
    WHERE.tell(q, tmp_path)                                    # (never an exception: the check's verdict stands)
    assert "fatal_points" not in q and q["fatal_count"] == 3, "how many there are is known all the same"
    told = WHERE.unplaced_words(q)
    assert "the mesh also has 3 open cells with no place known" in told and f"writeMeshObj did not finish: {why}" in told
    assert "incorrectly oriented faces with no place known: checkMesh's list of them could not be read" in told
    assert why in WHERE.places_of(tmp_path, [("cellSet", "nonClosedCells")])[1]


def test_a_face_wrong_in_two_ways_is_one_face(tmp_path, monkeypatch):
    sets = tmp_path / "constant" / "polyMesh" / "sets"
    sets.mkdir(parents=True)
    (sets / "wrongOrientedFaces").write_text("2(7 8)")
    (sets / "zeroAreaFaces").write_text("2(8 9)")
    monkeypatch.setattr(WHERE, "run_guarded", lambda cmd, cwd, **kw: (tmp_path / "f.obj").write_text(
        "".join(f"v {i} 0 0\n" for i in WHERE.labels_of(sets / cmd[-1].split()[-1]))))
    q = {"fatal": ["incorrectly oriented faces", "zero-area faces"]}
    WHERE.tell(q, tmp_path)
    assert q["fatal_count"] == 3 and sorted(p[0] for p in q["fatal_points"]) == [7.0, 8.0, 9.0] and "fatal_unplaced" not in q


def test_every_fault_checkmesh_writes_a_set_for_is_looked_for_there():
    # (a fault with no set of its own: the words of an empty patch, a repeated or missing point, a broken topology)
    from meshpipeline.engines import checkmesh_validity as V
    words = {w for _m, w in (*V.CHECKMESH_FATAL, *V.STARRED_FATAL)}
    assert set(WHERE.LOCATED) <= words
    assert words - set(WHERE.LOCATED) == {"empty patches on a 3D mesh", "duplicate faces or points", "broken mesh topology",
                                          "faces that name points the mesh does not have"}


# -- the driver's decision ---------------------------------------------------------------------


FATAL = {"fatal": ["incorrectly oriented faces"], "fatal_points": [[0.5, 0.5, 0.002]]}


