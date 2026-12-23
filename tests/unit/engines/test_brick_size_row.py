"""NOTE-spec24: a size asked on the analysis model is judged on the delivered mesh, with a row of its own.

Dev, 11 Dec, job 0207a014 ("solid FEA, make the mesh hexahedral, 2 mm elements"): 69,504 bricks at 2 mm, and the
result said "Of the 1 thing you asked for" - the 2 mm had no row.
"""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines import mesh_requirements as MR

SPEC = {"bodies": {"Part_1": {"treatment": "solid_hex"}}}


def test_the_size_built_is_measured_on_the_mesh():
    """A plate built at 2 mm measures 2 mm across its bricks (the model route's own measure)."""
    pytest.importorskip("OCP.BRepPrimAPI")
    pytest.importorskip("gmsh")
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from tests.fea_fixtures import _box, _cut, _cyl

    from meshpipeline.engines import model_build as MB
    from meshpipeline.engines import model_route as MRT
    from meshpipeline.engines import plate_prism as pp

    shape = _cut(_box(0, 0, 0, 80, 50, 10), _cyl(40, 25, 0, 5.0, 10.0))
    with TemporaryDirectory() as tmp:
        m, _rec_ = MB.build(None, Path(tmp), names=["Part_1"], spec_raw=SPEC, solids=[pp.solids_of(shape)[0]],
                            whole_size_mm=2.0)
    got = MRT.built_sizes(m)["Part_1"]
    assert MR.global_met(2.0, got["across"]) and abs(got["through"] - 2.0) < 1e-6
    # every edge of every brick was read: the same median by hand
    bl = next(b for b in m.blocks if b.kind == "CHEXA")
    x, c = np.asarray(m.nodes, float), np.asarray(bl.conn, int) - 1
    by_hand = np.median(np.concatenate([np.linalg.norm(x[c[:, i]] - x[c[:, j]], axis=1)
                                        for i, j in ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4))]))
    assert abs(by_hand - got["across"]) < 1e-3
