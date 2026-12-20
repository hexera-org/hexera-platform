# Responsibility: Verify VER-any6..VER-any8 at the region tools - a better-quality re-lay whose one worst element is not
# better is kept when the area's shapes are clearly more even (said with the numbers).
# Boundaries: pure - measured dicts, no mesh.
from __future__ import annotations

from meshpipeline.engines.gmsh import fea_region_tools as RT


def _m(low=(0.0146, 0.003), low_n=(18, 4), p5=(0.464, 0.52), mean=(0.659, 0.68), worst=(0.338, 0.31)):
    return {"shape_low_share": list(low), "shape_low_n": list(low_n), "shape_p5": list(p5), "shape_mean": list(mean),
            "worst_shape": list(worst)}


def test_more_even_keeps_a_relay_whose_one_worst_is_not_better():
    said = RT.more_even(_m())
    assert said.startswith("the shapes there are more even") and "18 -> 4" in said and "0.34 -> 0.31" in said


def test_more_even_needs_every_measure_to_hold():
    assert not RT.more_even(_m(low=(0.0146, 0.013)))            # the poor ones barely fewer
    assert not RT.more_even(_m(p5=(0.464, 0.45)))                # the 5th percentile lower
    assert not RT.more_even(_m(mean=(0.659, 0.65)))              # the mean lower
    assert not RT.more_even(_m(worst=(0.338, 0.25)))             # the worst gave more than WORST_GIVE
    assert not RT.more_even(_m(low=(0.0, 0.0)))                  # nothing poor to begin with
    assert not RT.more_even({})


