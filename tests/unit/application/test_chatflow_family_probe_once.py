# Responsibility: The family's count test is paid once for the same part, commands and aim (chat flow, 20 Dec: the
# ~3 min family turn of session a4bc4847 re-ran the part read and its test meshes on every propose_family call).
from __future__ import annotations

from meshpipeline.application import version_service as VS

CMDS = [{"op": "size", "where": ["all"], "size_mm": 2.5}]


def _probe(calls):
    def probe(session_id, scaled, *, ratio, guess, engine, levels, **_):
        calls.append(session_id)
        return [(1.0, 20000.0), (1.69, 6000.0)]
    return probe


def test_the_same_count_test_runs_once_and_a_changed_one_runs_again():
    calls: list = []
    old = VS.use_count_probe(_probe(calls))
    VS._COUNT_TESTS.clear()
    try:
        a = VS.count_test("s-once", CMDS, 1.3, 200000, engine=None)
        b = VS.count_test("s-once", CMDS, 1.3, 200000, engine=None)
        assert a == b and a[0] is not None and len(calls) == 1
        VS.count_test("s-once", [{**CMDS[0], "size_mm": 2.0}], 1.3, 200000, engine=None)
        VS.count_test("s-other", CMDS, 1.3, 200000, engine=None)
        assert len(calls) == 3
    finally:
        VS.use_count_probe(old)
        VS._COUNT_TESTS.clear()
