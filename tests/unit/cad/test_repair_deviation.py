# Responsibility: Verify the deviation evidence - the sampled maximum distance from a repaired
#                 surface to the upload - is the max of its samples, is None (never a raise) on any
#                 failure or spent budget, selects the right faces, and is attached to a committed
#                 package only under the mesh-probe posture.
from __future__ import annotations

import pytest

from meshpipeline.cad.repair import deviation
from meshpipeline.cad.repair.deviation import surface_deviation_mm
from meshpipeline.pipeline.repair_receipt import _deviation_rows

_POINTS = [(1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (3.0, 0.0, 0.0)]


def _sampler(*_args):
    return _POINTS, 1, 0


def test_deviation_is_max_of_samples():
    got = surface_deviation_mm("b", "a", sampler=_sampler, distance=lambda p: p[0] * 0.5)
    assert got == 1.5


def test_failure_is_none_not_raise():
    def boom(_p):
        raise RuntimeError("kernel")

    assert surface_deviation_mm("b", "a", sampler=_sampler, distance=boom) is None
    assert surface_deviation_mm("b", "a", sampler=lambda *a: ([], 0, 0), distance=lambda p: 1.0) is None

    def bad_sampler(*_a):
        raise ValueError("no faces")

    assert surface_deviation_mm("b", "a", sampler=bad_sampler, distance=lambda p: 1.0) is None
    # Real shapes that are not shapes: still None, never a raise.
    assert surface_deviation_mm("not a shape", "nor this") is None


def test_budget_bounds_sampling():
    now = {"t": 0.0}
    seen: list = []

    def distance(p):
        seen.append(p)
        now["t"] += 1.0
        return 1.0

    got = surface_deviation_mm("b", "a", budget_s=1.5, sampler=_sampler, distance=distance,
                               clock=lambda: now["t"])
    assert got is None                      # a partial maximum is never reported as the answer
    assert len(seen) < len(_POINTS)         # and the work stopped when the budget did


def test_faces_filter_selects_new_fingerprints(monkeypatch):
    names = {"before": [("f1", "F1"), ("f2", "F2")],
             "after": [("f1", "F1"), ("f2", "F2"), ("f3", "F3"), ("f4", "F4")]}
    monkeypatch.setattr(deviation, "_named_faces", lambda shape, *, quantum: names[shape])
    monkeypatch.setattr(deviation, "_diagonal_of", lambda shape: 100.0)

    assert deviation._select_faces("before", "after", ()) == ["F3", "F4"]
    assert deviation._select_faces("before", "after", ("f2", "f4")) == ["F2", "F4"]
    assert deviation._select_faces("before", "after", ("nope",)) == []


def test_result_carries_its_own_sparseness_and_measured_empty_is_not_a_failure():
    got = deviation.measure_deviation("b", "a", sampler=lambda *a: (_POINTS, 2, 1),
                                      distance=lambda p: 1.0)
    assert (got.mm, got.samples, got.faces, got.faces_skipped) == (1.0, 3, 2, 1)
    empty = deviation.measure_deviation("b", "a", sampler=lambda *a: ([], 0, 0),
                                        distance=lambda p: 1.0)
    assert (empty.mm, empty.faces) == (None, 0)           # nothing to measure
    failed = deviation.measure_deviation("b", "a", sampler=lambda *a: 1 / 0)
    assert (failed.mm, failed.faces) == (None, None)      # could not measure


def test_faces_are_named_at_the_quantum_of_the_ops_input_shape(monkeypatch):
    seen: list[float] = []

    def named(shape, *, quantum):
        seen.append(quantum)
        # the face is named "q<quantum>" so only the matching quantum finds it in `faces`
        return [(f"q{quantum}", "F")]

    monkeypatch.setattr(deviation, "_named_faces", named)
    monkeypatch.setattr(deviation, "_diagonal_of", lambda shape: 100.0)
    ops_quantum = deviation.quantum_for(250.0)
    assert deviation.quantum_for(100.0) != ops_quantum
    # the op named it at the diagonal of ITS input (250); before_shape's own (100) would miss it
    assert deviation._select_faces("b", "a", (f"q{ops_quantum}",), (250.0,)) == ["F"]
    assert deviation._select_faces("b", "a", (f"q{ops_quantum}",)) == []


# RECEIPT


def _record(*packages):
    return {"measurements": {"regions": {"packages": list(packages)}}}


def test_receipt_words_the_largest_committed_deviation_as_a_sampled_lower_bound():
    rows = _deviation_rows(_record(
        {"status": "committed", "deviation_mm": 0.2},
        {"status": "committed", "deviation_mm": 125.0, "deviation_samples": 36,
         "deviation_faces": 3},
        {"status": "reverted", "deviation_mm": 900.0}))
    assert len(rows) == 1
    assert rows[0]["value"] == "at least 125 mm"
    assert "sampled: 36 points on 3 faces" in rows[0]["why"]
    assert "new surface filling an opening" in rows[0]["why"]
    assert _deviation_rows(_record({"status": "committed"})) == []
    assert _deviation_rows({}) == []


# A FACE-REMOVING PACKAGE IS MEASURED (lane A's 0053_00531146 objection run: fix_small_faces
# removes faces and declares none added or rebuilt, so the deviation selected nothing, read
# "not measured: no faces", and the reviewer rejected on a field no author could ever satisfy).


def _box(x=10.0, y=10.0, z=10.0, at=(0.0, 0.0, 0.0)):
    pytest.importorskip("OCP")
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    return BRepPrimAPI_MakeBox(gp_Pnt(*at), x, y, z).Shape()


def _top_fingerprint(shape):
    from meshpipeline.cad.repair.identity import quantum_for

    named = deviation._named_faces(shape, quantum=quantum_for(deviation._diagonal_of(shape)))
    for name, face in named:
        box = deviation._box_of(face)
        if box["bbox_min"][2] > 9.0:
            return name
    raise AssertionError("no top face")


def test_a_removal_is_measured_on_the_faces_that_took_over_its_region():
    before = after = _box()
    result = deviation.measure_deviation(before, after,
                                         removed=((before, (_top_fingerprint(before),)),))
    assert result.basis == deviation.BASIS_ADJACENT
    assert result.mm is not None and result.mm == pytest.approx(0.0, abs=1e-6)
    assert result.samples > 0 and result.faces >= 4


def test_a_removal_with_no_neighbour_left_falls_back_to_a_whole_part_sample():
    after = _box()
    elsewhere = _box(at=(100.0, 100.0, 100.0))
    result = deviation.measure_deviation(after, after,
                                         removed=((elsewhere, (_top_fingerprint(elsewhere),)),))
    assert result.basis == deviation.BASIS_WHOLE
    assert result.mm is not None and result.faces == 6 and result.samples > 0


def test_no_removal_and_no_changed_face_still_reads_no_faces():
    # Missing still reads missing: only a REMOVAL reaches the fallbacks.
    shape = _box()
    result = deviation.measure_deviation(shape, shape)
    assert result.mm is None and result.faces == 0
    assert result.basis == deviation.BASIS_CHANGED


# --- the samples are measured in a bounded child (audit row 3) --------------------------------


def _vertices(monkeypatch):
    """The one kernel call deviation still makes in the parent is making a vertex; stub it."""
    monkeypatch.setattr(deviation, "_vertex", lambda point: f"vertex{point}")


def _batch(monkeypatch, answers):
    seen: dict = {}

    def _distances(shapes, pairs, *, budget_s, bounds=None, tol=0.0):
        seen.setdefault("calls", 0)
        seen["calls"] += 1
        seen.update(shapes=shapes, pairs=pairs, budget_s=budget_s)
        return answers

    monkeypatch.setattr(deviation.occ_distance, "distances", _distances)
    return seen


def _ok(value):
    return {"min_distance_mm": value, "point_a": None, "point_b": None,
            "distance_status": "measured"}


def test_every_sample_is_measured_in_one_child(monkeypatch):
    """THE K-FOLD COST IS WHY IT IS ONE CHILD. The deviation runs inside every tournament
    rehearsal and measures up to `samples` points; a child per point would pay interpreter
    start-up per sample. One child measures all of them against the before shape."""
    _vertices(monkeypatch)
    seen = _batch(monkeypatch, [_ok(0.5), _ok(2.5), _ok(1.0)])

    got = deviation.measure_deviation("before", "after", sampler=lambda *a: (_POINTS, 2, 0),
                                      budget_s=9.0)

    assert seen["calls"] == 1
    assert seen["shapes"][0] == "before", "every sample is measured against the BEFORE shape"
    assert seen["pairs"] == [(0, 1), (0, 2), (0, 3)]
    assert got.mm == 2.5 and got.samples == 3


def test_a_sample_the_child_never_answered_is_not_a_deviation(monkeypatch):
    """A MAXIMUM OVER PART OF THE SAMPLES IS A LOWER BOUND, NOT THE DEVIATION. Elsewhere a
    partial batch is worth keeping; here it is not, because the answer is the WORST point and the
    unmeasured one may be it. So an incomplete batch reads exactly as the spent budget did: not
    measured, and the reviewer sees no number rather than a flattering one."""
    from meshpipeline.cad.repair import occ_distance

    _vertices(monkeypatch)
    _batch(monkeypatch, [_ok(0.5),
                         {**occ_distance.UNMEASURED, "distance_status": "unmeasured: "
                          "budget_spent"},
                         _ok(1.0)])

    got = deviation.measure_deviation("before", "after", sampler=lambda *a: (_POINTS, 2, 0),
                                      budget_s=9.0)

    assert got.mm is None and got.faces is None


def test_a_kernel_refusal_is_not_a_deviation_either(monkeypatch):
    """`_distance_to` raised when the kernel did not finish, and the caller turned that into "not
    measured". A refused pair keeps that meaning - it is not a measurement of zero."""
    from meshpipeline.cad.repair import occ_distance

    _vertices(monkeypatch)
    _batch(monkeypatch, [_ok(0.5),
                         {**occ_distance.UNMEASURED,
                          "distance_status": "unmeasured: the kernel gave no distance"},
                         _ok(1.0)])

    assert deviation.measure_deviation("before", "after", sampler=lambda *a: (_POINTS, 2, 0),
                                       budget_s=9.0).mm is None


def test_the_batch_gets_what_is_left_of_the_budget_not_the_whole_of_it(monkeypatch):
    """The budget covers the sampling too, so the child may only have what the selection left."""
    _vertices(monkeypatch)
    seen = _batch(monkeypatch, [_ok(1.0)] * 3)
    ticks = iter([100.0, 104.0, 104.0, 104.0])

    deviation.measure_deviation("before", "after", sampler=lambda *a: (_POINTS, 2, 0),
                                budget_s=10.0, clock=lambda: next(ticks))

    assert seen["budget_s"] == pytest.approx(6.0)
