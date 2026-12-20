# Responsibility: Verify NOTE-41: a size typed for the whole mesh and read again by the parts reader (for the part, the
# rest or the whole file, or at the same size) is one ask with one row, never "replaced on the part by" itself; and
# the whole mesh's size is measured on its surface triangles (read off the tetrahedra), not on the tetrahedra inside.
# F01 (dev, 11 Dec, "mesh this for stress, 5mm elements overall"): told "0 met, 1 not met - about 6.52 mm".
# Boundaries: synthetic tetrahedra and plans; no model, no mesher.
from __future__ import annotations

import pytest

from meshpipeline.engines import fea_requirements as FR
from meshpipeline.engines import promises as PK

SAID = "mesh this for stress, 5mm elements overall"
REQ = {"sizes": {"global_mm": 5.0},
       "rows": [{"id": "r1", "field": "global", "asked": "global element size 5 mm", "quote": SAID}]}


def _whole_promises():
    return PK.build(req=REQ)["promises"]


@pytest.mark.parametrize("entry", [
    {"rest": True},                               # the parts reader's "the rest" - on a one-part file, the part
    {"whole": True},                              # its "the whole file"
    {},                                           # the part, at the very size asked for the whole mesh
])
def test_the_same_size_read_twice_is_one_ask_and_met(entry):
    sizes = {"Part_1": {"min_m": 0.005, "max_m": 0.005, "quote": SAID, **entry}}
    (r,), _ = PK.check_solid(_whole_promises(), sizes, req=REQ, part_ids=["Part_1"])
    assert r["outcome"] == PK.MET, r
    plan = {"user_sizes": sizes}
    assert FR.replaced_global(plan, 5.0) is None


def test_a_part_given_another_size_still_replaces_the_whole_mesh_size():
    sizes = {"Part_1": {"min_m": 0.003, "max_m": 0.003, "quote": "3 mm on the bracket"}}
    (r,), _ = PK.check_solid(_whole_promises(), sizes, req=REQ, part_ids=["Part_1"])
    assert r["outcome"] == PK.NOT_MET and "given 3 mm instead" in r["said"]
    assert FR.replaced_global({"user_sizes": sizes}, 5.0) == {"mm": 3.0, "quote": "3 mm on the bracket"}
    # the parts reader's "the rest" at another size is still the whole mesh's size read again, not a replacement
    assert FR.replaced_global({"user_sizes": {"Part_1": {**sizes["Part_1"], "rest": True}}}, 5.0) is None

