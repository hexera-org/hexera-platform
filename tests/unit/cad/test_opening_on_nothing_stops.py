"""An opening of the user's that lies on no opening of the part stops the staging, named and placed, on every mesher: it
is never turned into wall by code. Synthetic shapes, no CAD kernel."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.cad import internal_surface as IS
from meshpipeline.cad.stl_io import _box_triangles, write_stl_binary
from meshpipeline.engines.port_binding import BindError

_spec = importlib.util.spec_from_file_location("_internal_surface_shapes", Path(__file__).with_name(
    "test_internal_surface.py"))
assert _spec is not None and _spec.loader is not None
_shapes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_shapes)
_ports, _tube = _shapes._ports, _shapes._tube


def _with(*extra):
    p = _ports()
    for k, near in enumerate(extra):
        p.insert(2, {"name": f"vent_{k + 1}", "type": "outlet", "near_mm": list(near), "diameter_mm": 20.0})
    return p


def test_every_opening_on_no_hole_is_named_and_placed_in_the_one_stop():
    with pytest.raises(BindError, match="match no open end") as got:
        IS.stage_triangles(_tube(0.05), intake_patches=_with((150, 0, 0), (150, 80, 0)))
    assert "vent_1" in str(got.value) and "vent_2" in str(got.value)
    assert sorted(got.value.at_mm) == [[150.0, 0.0, 0.0], [150.0, 80.0, 0.0]]


def test_nothing_in_the_staging_can_turn_an_opening_into_wall():
    from meshpipeline.cad.alpha_wrap import inside_stage
    from meshpipeline.engines.bodyfit import internal
    for mod, gone in ((IS, "leave_as_wall"), (IS, "write_left_as_wall"), (internal, "leave_out_openings"),
                      (inside_stage, "bind_or_wrap"), (internal, "rewrap_wall"), (internal, "triangle_wall_staging")):
        assert not hasattr(mod, gone), gone


# a 20 x 20 x 100 mm duct staged from the CAD's faces, its lids at z = 0 and z = 0.1 m; the vent is marked beside it
def _staged(ws: Path) -> dict:
    d = ws / "_internal_stls"
    d.mkdir(parents=True)
    box = np.asarray(_box_triangles((0.0, 0.0, 0.0), (0.02, 0.02, 0.1)), float)
    z = box.mean(axis=1)[:, 2]
    stls = {}
    for k, tris in {"wall": box[~np.isclose(z, 0.0) & ~np.isclose(z, 0.1)], "inlet": box[np.isclose(z, 0.0)],
                    "outlet_1": box[np.isclose(z, 0.1)]}.items():
        write_stl_binary(d / f"{k}.stl", tris)
        stls[k] = str(d / f"{k}.stl")
    return {"stls": stls, "openings": {"inlet": {"area": 4e-4, "centroid": [0.01, 0.01, 0.0]},
                                       "outlet_1": {"area": 4e-4, "centroid": [0.01, 0.01, 0.1]}},
            "bbox_min": [0.0, 0.0, 0.0], "bbox_max": [0.02, 0.02, 0.1], "interior_point": [0.01, 0.01, 0.05],
            "wall_bounds_fluid": True}


DECLARED = [{"name": "wall", "type": "wall"}, {"name": "feed", "type": "inlet", "near_mm": [10, 10, 0]},
            {"name": "exit", "type": "outlet", "near_mm": [10, 10, 100]},
            {"name": "vent", "type": "outlet", "near_mm": [150, 10, 50]}]


def test_the_hex_cores_staging_stops_on_it(tmp_path):
    from meshpipeline.engines.bodyfit.internal import finish_staging
    with pytest.raises(BindError, match="vent"):
        finish_staging(tmp_path, {"intake_patches": DECLARED}, _staged(tmp_path))
    assert set(finish_staging(tmp_path, {"intake_patches": DECLARED[:3]}, _staged(tmp_path / "b"))["openings"]) == {"feed", "exit"}


def test_netgens_staging_stops_on_it(tmp_path, monkeypatch):
    from meshpipeline.engines.netgen import staging as NS
    monkeypatch.setattr(IS, "stage_internal", lambda *a, **kw: _staged(tmp_path / "s"))
    with pytest.raises(BindError, match="vent"):
        NS.stage_declared(tmp_path, geometry_path=str(tmp_path / "part.step"), prepared=None, intake_patches=DECLARED,
                          input_kind="fluid-domain")
