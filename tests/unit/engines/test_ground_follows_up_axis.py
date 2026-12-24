# Responsibility: Verify the ground follows the up axis the user confirmed (INS-9): the floor face,
# the domain, the contact measurement, the extent gate and the intake's check all use it, a flow
# along the ground is never refused, and a flow into the ground is asked about in plain words.
# Boundaries: pure functions only (no mesher, no store).
"""Areen, shared dev, 2026-10-28: a Y-up file, a ground plane chosen, flow along -z (along the ground
of a Y-up file). The intake refused it: "The ground plane conflicts with flow along -z, because the
ground must be horizontal ... use a horizontal flow direction (+x, -x, +y, or -y), or remove the
ground patch". Every ground site hard-coded +z up; the stage already asks which way is up."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.agents.intake.validation import _validate_ground_plane
from meshpipeline.engines import ground_plane as gp
from meshpipeline.engines.domain_extent_gate import _axis_margins
from meshpipeline.engines.ground_contact import measure_contact
from meshpipeline.engines.snappy import snappy_runner as R

GROUNDED = [{"name": "car", "type": "wall"}, {"name": "ground", "type": "wall"},
            {"name": "farfield", "type": "farfield"}]


@pytest.mark.parametrize("up,floor", [("+z", (2, "min")), ("-z", (2, "max")), ("+y", (1, "min")),
                                      ("-y", (1, "max")), ("+x", (0, "min"))])
def test_the_floor_is_under_the_up_axis(up, floor):
    assert gp.floor_of(up) == floor and gp.up_word(floor) == up


@pytest.mark.parametrize("up", ["", None, "sideways"])
def test_no_floor_is_assumed_for_an_up_nobody_set(up):
    with pytest.raises(gp.UpNotSet, match="nothing is assumed"):
        gp.floor_of(up)


@pytest.mark.parametrize("up", ["+z", "-z", "+y", "-y", "+x", "-x"])
def test_the_up_frame_is_a_rotation(up):
    rng = np.random.default_rng(1)
    pts = rng.normal(size=(50, 3))
    f = gp.floor_of(up)
    there = gp.to_up_frame(pts, f)
    np.testing.assert_allclose(np.linalg.norm(there, axis=-1), np.linalg.norm(pts, axis=-1))
    # the up direction becomes +z, and it is a rotation (no mirror): det +1
    m = gp.to_up_frame(np.eye(3), f)
    assert np.isclose(np.linalg.det(m), 1.0)
    up_vec = np.zeros(3)
    up_vec["xyz".index(up[1])] = 1.0 if up[0] == "+" else -1.0
    np.testing.assert_allclose(gp.to_up_frame(up_vec, f), [0.0, 0.0, 1.0], atol=1e-12)


def _box(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    v = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                  [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]])
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return v[np.array(f)]


def test_the_contact_is_measured_along_the_up_axis():
    # a block standing on y = 0.1 in a Y-up file: seated, its floor at y = 0.1
    tris = _box((0.0, 0.1, -0.5), (2.0, 1.0, 0.5))
    c = measure_contact(gp.to_up_frame(tris, (1, "min")))
    assert c.kind == "seated" and c.floor_z == pytest.approx(0.1)
    dmin = [-5.0, -5.0, -5.0]
    R._lay_floor(dmin, [0.0, 0.1, -0.5], c, dmax=[9.0, 9.0, 9.0], bmax=[2.0, 1.0, 0.5], floor=(1, "min"))
    assert dmin[1] == pytest.approx(0.1)
    # the same block drawn -y up (standing on y = -0.1, body below it): floor on y-max
    tris = _box((0.0, -1.0, -0.5), (2.0, -0.1, 0.5))
    c = measure_contact(gp.to_up_frame(tris, (1, "max")))
    dmax = [9.0, 9.0, 9.0]
    R._lay_floor([-5.0] * 3, [0.0, -1.0, -0.5], c, dmax=dmax, bmax=[2.0, -0.1, 0.5], floor=(1, "max"))
    assert dmax[1] == pytest.approx(-0.1)


def test_the_extent_gate_seats_the_floor_under_the_up_axis():
    box = {"xmin": -8, "xmax": 20, "ymin": 0.1, "ymax": 8, "zmin": -8, "zmax": 8}
    body = {"xmin": 0, "xmax": 4, "ymin": 0.1, "ymax": 1.5, "zmin": -0.9, "zmax": 0.9}
    m = _axis_margins(box, body, 4.0, "+x", grounded=True, floor=(1, "min"))
    # y-min touches the body by design: the vertical room is the room above, not zero
    assert all(v is None or getattr(v, "margin", 1) > 0 for v in m.values())


@pytest.mark.parametrize("up,flow,refused", [
    ("+y", "-z", False),        # Areen's case: along the ground of a Y-up file
    ("+y", "+x", False),
    ("+y", "-y", True),         # into the ground
    ("+z", "-z", True),         # the old rule, still right on a Z-up file
    (None, "+z", False),        # (which way is up is not set: nothing is said of the floor)
    ("-x", "+y", False),
])
def test_the_intake_refuses_only_a_flow_into_the_ground(up, flow, refused):
    errs = _validate_ground_plane(GROUNDED, flow, up)
    assert bool(errs) is refused
    if refused:
        assert "runs into the ground" in errs[0] and "Up control" in errs[0]
        assert "horizontal" not in errs[0]


def _round_body(floor, n=24):
    """A ball of radius 0.2 on the floor of a file with this floor (it meets it at a point: the floor is raised into it)."""
    t, p = np.linspace(0, np.pi, n + 1), np.linspace(0, 2 * np.pi, 2 * n + 1)
    at = lambda i, j: 0.2 * np.stack([np.sin(t[i]) * np.cos(p[j]), np.sin(t[i]) * np.sin(p[j]), np.cos(t[i])], -1)  # noqa: E731
    i, j = (a.ravel() for a in np.meshgrid(range(n), range(2 * n), indexing="ij"))
    tris = np.concatenate([np.stack([at(i, j), at(i + 1, j), at(i + 1, j + 1)], 1),
                           np.stack([at(i, j), at(i + 1, j + 1), at(i, j + 1)], 1)])
    area = np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1)
    return gp.from_up_frame(tris[area > 1e-9] + np.array([0.0, 0.0, 0.3]), floor)


@pytest.mark.parametrize("body", ["block", "ball"])
@pytest.mark.parametrize("up", ["+z", "-z", "+y", "-y", "+x", "-x"])
def test_snappy_writes_the_ground_under_the_body_whichever_way_is_up(body, up, tmp_path, monkeypatch):
    """22 Dec: every Snappy case laid its ground on z-min, so a car drawn Y-up stood with the road at its side. The case
    itself: the face of the box the ground is, where it lies, and the line it meets the body on, in the file's own axes."""
    import json
    import re

    from tests.unit.contracts.test_approved_equals_delivered import prepared_surface

    from meshpipeline.cad.stl_io import write_stl_binary
    from meshpipeline.engines import far_field as FF
    floor = gp.floor_of(up)
    ax, side = floor
    tris = (gp.from_up_frame(_box((0.0, -0.2, 0.1), (1.0, 0.2, 0.5)), floor) if body == "block" else _round_body(floor))
    write_stl_binary(tmp_path / "input.stl", tris)
    monkeypatch.setattr(R, "prepare_surface", lambda *_a, **_k: {"surface_name": "car", "feature_file": "car.eMesh"})
    lo, hi = tris.reshape(-1, 3).min(0), tris.reshape(-1, 3).max(0)
    flow = f"+{'xyz'[(ax + 1) % 3]}"
    dmin, dmax = FF.far_field_box(lo.tolist(), hi.tolist(), {"up": 5.0, "down": 10.0, "side": 5.0, "vert": 5.0}, flow_axis=flow, up_axis=up)
    (tmp_path / "system").mkdir()
    (tmp_path / "far_field_request.json").write_text(json.dumps({"flow_axis": flow, "up_axis": up}))
    got = R.configure_mesh(tmp_path, geometry_file="input.stl", strategy={"max_cells": 200_000}, wall_patch="car",
                           contract_patches=GROUNDED, args={"domain_min": dmin, "domain_max": dmax, "up_axis": up},
                           cell_budget=10**7, surface=prepared_surface(tmp_path / "input.stl"))
    assert got["success"], got
    text = (tmp_path / "system" / "blockMeshDict").read_text()
    assert f"ground {{ type wall; faces ({R._BOX_FACES[(ax, side)]}); }}" in text
    corners = np.array([[float(v) for v in c.split()] for c in re.findall(
        r"\(([-+.\deE]+ [-+.\deE]+ [-+.\deE]+)\)", text.split("vertices")[1].split("blocks")[0])])
    face = {"min": corners.min(0), "max": corners.max(0)}
    foot = lo[ax] if side == "min" else hi[ax]
    into = (face[side][ax] - foot) * (1 if side == "min" else -1)
    tall = hi[ax] - lo[ax]
    assert got["ground_floor"]["axis"] == ax and got["ground_floor"]["side"] == side
    assert got["ground_floor"]["at"] == pytest.approx(face[side][ax], abs=1e-5)
    if body == "block":
        assert into == pytest.approx(0.0, abs=1e-6)
    else:
        assert 0.0 < into < 0.06 * tall
        points = np.array([[float(v) for v in c.split()] for c in re.findall(
            r"\(([-+.\deE]+ [-+.\deE]+ [-+.\deE]+)\)", next(tmp_path.rglob(R.CONTACT_LINE_FILE)).read_text())])
        np.testing.assert_allclose(points[:, ax], face[side][ax], atol=1e-5)
        assert (points >= lo - 1e-6).all() and (points <= hi + 1e-6).all()
    # the other five sides keep their room round the body
    away = [(a, s) for a in range(3) for s in ("min", "max") if (a, s) != (ax, side)]
    assert all((lo[a] - face["min"][a] if s == "min" else face["max"][a] - hi[a]) > 0.5 * tall for a, s in away)


@pytest.mark.parametrize("up", ["+z", "-z", "+y", "-y", "+x", "-x"])
def test_points_come_back_from_the_up_frame(up):
    pts, f = np.random.default_rng(2).normal(size=(40, 3)), gp.floor_of(up)
    np.testing.assert_allclose(gp.from_up_frame(gp.to_up_frame(pts, f), f), pts)
    assert gp.into_the_ground("road", f, f[0]) and not gp.into_the_ground("road", f, (f[0] + 1) % 3)
