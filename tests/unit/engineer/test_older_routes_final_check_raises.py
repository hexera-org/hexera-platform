# Responsibility: Verify wave 7 cfd R3: when the product's final check (the route's final_check, e.g.
# engines/cfd_engineer.final_check) raises on a build, the build is recorded as NOT JUDGED - a miss of its own, never []
# and never "product_check": "passes" - and the delivery's words say the check could not run.
# Boundaries: a real gmsh build on a synthetic part with recorded model replies; no database.
# Collaborates with: engineer/session.py (_final_misses, NOT_JUDGED_CHECK).
from __future__ import annotations

import asyncio

import pytest
from tests.unit.engineer.recorded import Recorded, decide, derived, reply

from meshpipeline.engineer import session as S

gmsh_needed = pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")

Q1 = {"id": "Q1", "says": "no inverted elements", "kind": "quality", "measure": {"what": "inverted"}, "at_most": 0}


def _raises(rec, facts):
    raise KeyError("quality")


@gmsh_needed
def test_a_final_check_that_raises_is_never_recorded_as_passing(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import checker_passes, session

    eng = Recorded([reply(("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("6 mm")}}),
                          ("state_plan", {"message": "Blocks at about 6 mm.", "acceptance": [Q1]}), ("build", {})),
                    reply(("look_views", {"build": "b1", "show": ["iso"]}), decide()),
                    reply(("report", {"message": "Delivered: blocks at about 6 mm."}))],
                   when_empty=reply(("report", {"message": "Delivered."})))
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker_passes(), rebuilds=0, checker_sendbacks=0)
    s.final_check = _raises
    out = asyncio.run(s.turn("blocks about 6 mm"))

    final = s.s["builds"]["b1"]["final_check"]
    assert final and final[0].get("not_judged") and final[0]["what"] == S.NOT_JUDGED_CHECK
    assert s.s["builds"]["b1"]["scores"]["product_check"] > 0          # never scored as a pass
    assert out.delivered == "b1"                                       # one check that cannot run never ends a run
    assert S.NOT_JUDGED_CHECK[1:] in " ".join(out.messages)            # ... and the delivery says it plainly
