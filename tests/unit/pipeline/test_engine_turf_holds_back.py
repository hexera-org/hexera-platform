# Responsibility: Verify a run is never moved on its own to an engine whose declared turf marks the case weak or outside (INT-tmp29).
"""INT-tmp29: the hex core takes a triangle file in internal flow (INT-tmp1) but declares it weak there - no delivered
evidence yet - so it is held back on such a file; on a CAD file, where it is at home, it is not. The turf reading
alone, over a request's declared facts (engine_fallback.turf_holds_back, also read by the ENG-10 candidates of
able_engines). The ladder walks of a 3D cfMesh run these tests once pinned are Opus's run (clean-out decision 9)."""
from __future__ import annotations

from meshpipeline.pipeline import engine_fallback as lad

_STEP = {"ref": {"original_filename": "part.step", "suffix_hint": ".step"}}
_STL = {"ref": {"original_filename": "phantom.stl", "suffix_hint": ".stl"}}


def _request(**kw) -> dict:
    s = {"purpose": "internal_cfd", "input_kind": "body-surface", "geometry": _STL,
         "engine_ladder": {"passages": 2, "passages_source": lad.PASSAGES_STAGED}}
    s.update(kw)
    return s


def test_the_hex_core_is_held_back_on_a_triangle_file_in_internal_flow():
    assert lad.turf_holds_back("bodyfit", _request())


def test_the_hex_core_is_not_held_back_on_a_cad_file_where_it_is_at_home():
    assert not lad.turf_holds_back("bodyfit", _request(geometry=_STEP))
    # asked about another form: what a CAD file of the same request would allow
    assert not lad.turf_holds_back("bodyfit", _request(), form="cad")


def test_a_fact_the_request_does_not_carry_says_nothing():
    assert not lad.turf_holds_back("bodyfit", _request(purpose=""))
    assert not lad.turf_holds_back("no-such-engine", _request())
