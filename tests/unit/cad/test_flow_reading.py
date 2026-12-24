# Responsibility: Verify the whole-shape reading (cad/flow_reading) on parts built on paper: a
# straight round bar, a bladed rotor, a car-like body, a half wing, an annular fluid passage and a
# thin pipe, a diffuser feeding a chamber - and that no body's shape says which way it is passed.
# Boundaries: numpy triangles only; no file, no model, no storage.
from __future__ import annotations

import math

import numpy as np

from meshpipeline.cad import flow_reading as fr
from meshpipeline.cad.stl_io import _box_triangles


# ------------------------------------------------------------------------- parts on paper ----
def _revolved(profile, axis: int = 0, n: int = 48) -> np.ndarray:
    """A closed body of revolution about `axis` through the origin: `profile` is (position, radius)
    pairs; ends with a radius are closed by flat discs."""
    a, b = [k for k in range(3) if k != axis]

    def pt(s, r, t):
        p = [0.0, 0.0, 0.0]
        p[axis], p[a], p[b] = s, r * math.cos(t), r * math.sin(t)
        return p

    tris = []
    for i in range(n):
        t0, t1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        for (s0, r0), (s1, r1) in zip(profile, profile[1:]):
            p00, p01, p10, p11 = pt(s0, r0, t0), pt(s0, r0, t1), pt(s1, r1, t0), pt(s1, r1, t1)
            tris += [(p00, p10, p11), (p00, p11, p01)]
        for s, r in (profile[0], profile[-1]):
            if r > 0:
                tris.append((pt(s, 0.0, 0.0), pt(s, r, t0), pt(s, r, t1)))
    return np.asarray(tris, dtype=float)


def _tube(r_in: float, r_out: float, length: float, n: int = 48) -> np.ndarray:
    """An annular solid along x: outer and inner walls and two flat ring ends."""
    tris = []
    for i in range(n):
        t0, t1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n

        def p(x, r, t):
            return [x, r * math.cos(t), r * math.sin(t)]

        for r in (r_in, r_out):
            tris += [(p(0, r, t0), p(length, r, t0), p(length, r, t1)), (p(0, r, t0), p(length, r, t1), p(0, r, t1))]
        for x in (0.0, length):
            tris += [(p(x, r_in, t0), p(x, r_out, t0), p(x, r_out, t1)), (p(x, r_in, t0), p(x, r_out, t1), p(x, r_in, t1))]
    return np.asarray(tris, dtype=float)


def _loft(root, tip, span: float) -> np.ndarray:
    """A closed solid lofted along +y from a polygon in x-z at y=0 to another at y=span."""
    tris = []
    m = len(root)
    for i in range(m):
        j = (i + 1) % m
        a0, a1 = [root[i][0], 0.0, root[i][1]], [root[j][0], 0.0, root[j][1]]
        b0, b1 = [tip[i][0], span, tip[i][1]], [tip[j][0], span, tip[j][1]]
        tris += [(a0, b0, b1), (a0, b1, a1)]
    for poly, y in ((root, 0.0), (tip, span)):
        c = [sum(p[0] for p in poly) / m, y, sum(p[1] for p in poly) / m]
        for i in range(m):
            j = (i + 1) % m
            tris.append((c, [poly[i][0], y, poly[i][1]], [poly[j][0], y, poly[j][1]]))
    return np.asarray(tris, dtype=float)


def _airfoil(chord: float, thick: float, camber: float, n: int = 40):
    """A cambered teardrop section in x-z, leading edge at x=0."""
    up, lo = [], []
    for i in range(n + 1):
        x = chord * (1 - math.cos(math.pi * i / n)) / 2
        t = thick * 5 * (0.2969 * math.sqrt(x / chord) - 0.126 * x / chord - 0.3516 * (x / chord) ** 2
                         + 0.2843 * (x / chord) ** 3 - 0.1036 * (x / chord) ** 4) * chord
        c = camber * chord * 4 * (x / chord) * (1 - x / chord)
        up.append((x, c + t))
        lo.append((x, c - t))
    return up + lo[-2:0:-1]


def _rotor(blades: int = 5) -> np.ndarray:
    """A hub along x with pitched flat blades round it."""
    parts = [_revolved([(-0.03, 0.0), (-0.03, 0.06), (0.03, 0.06), (0.03, 0.0)])]
    blade = np.asarray(_box_triangles((-0.004, 0.05, -0.03), (0.004, 0.32, 0.03)), dtype=float)
    pitch = math.radians(35)
    rp = np.array([[math.cos(pitch), 0, math.sin(pitch)], [0, 1, 0], [-math.sin(pitch), 0, math.cos(pitch)]])
    for k in range(blades):
        t = 2 * math.pi * k / blades
        rx = np.array([[1, 0, 0], [0, math.cos(t), -math.sin(t)], [0, math.sin(t), math.cos(t)]])
        parts.append(blade @ rp.T @ rx.T)
    return np.concatenate(parts)


def _car() -> np.ndarray:
    """A car-like block: a side profile with a sloped nose and a straight back, extruded across y."""
    side = [(0.0, 0.1), (0.3, 0.1), (0.5, 0.35), (1.2, 0.4), (1.5, 0.3), (1.5, 0.1), (1.5, 0.0), (0.0, 0.0)]
    body = _loft(side, side, 0.6)
    body[..., 1] -= 0.3
    return body


def _facts(flow="internal", kind="fluid-domain", body="single_solid", openings=()):
    return {"flow": flow, "input_kind": kind, "body_kind": body, "openings": [dict(o) for o in openings],
            "size_mm": [0, 0, 0], "notes": [], "confidence": {"input_kind": 0.7},
            "seed_point_m": None, "seed_point_mm": None}


def _mouth(i, centre, normal, d_mm, kind="disc", role="inlet"):
    return {"id": i, "kind": kind, "role": role, "name": role, "centroid_m": list(centre),
            "centroid_mm": [1000 * v for v in centre], "normal": list(normal), "diameter_mm": d_mm, "shape": "circle"}


def _read(tris, facts):
    reading = fr.read_flow(tris, facts)
    fr.apply_reading(facts, reading)
    return reading


# ------------------------------------------------------------------------------- the tests ----
def test_a_straight_round_bar_is_a_body_in_cross_flow_not_a_pipe_full_of_fluid():
    bar = _revolved([(0.0, 0.0), (0.0, 0.1), (0.6, 0.1), (0.6, 0.0)], axis=1)       # along y
    facts = _facts(openings=[_mouth(1, (0, 0.0, 0), (0, -1, 0), 200), _mouth(2, (0, 0.6, 0), (0, 1, 0), 200, role="outlet")])
    reading = _read(bar, facts)
    assert reading["symmetry"]["revolution"][1] and reading["symmetry"]["extruded"][1]
    assert facts["flow"] == "external" and facts["input_kind"] == "solid-body"
    assert any("straight convex bar" in n for n in facts["notes"])
    # a body in a flow keeps its two flat ends for a flip to "the fluid flows through it" (a
    # stirred tank's rotating zone, a shaft), drawn nowhere and sought no point inside
    assert [o["id"] for o in facts["openings"]] == [1, 2] and facts["seed_point_m"] is None
    from meshpipeline.application.geometry_check import stickered
    assert stickered(facts) == []
    assert not ({"flow_axis_reading", "grounded"} & set(facts))        # (which way it is passed is Opus's to say)


def test_blades_round_a_hub_turn_the_flow_along_their_axis_and_are_no_passage():
    rotor = _rotor(5)
    hub_bore = [_mouth(1, (-0.03, 0, 0), (-1, 0, 0), 40, kind="ring"),
                _mouth(2, (0.03, 0, 0), (1, 0, 0), 40, kind="ring", role="outlet")]
    facts = _facts(kind="body-surface", body="pipe_wall", openings=hub_bore)
    reading = _read(rotor, facts)
    assert reading["symmetry"]["order"][0] == 5 and not any(reading["symmetry"]["revolution"])
    assert facts["flow"] == "external" and facts["body_kind"] == "rotor"
    assert "direction" not in reading and not ({"flow_axis_reading", "grounded"} & set(facts))


def test_a_car_like_body_is_mirrored_and_its_direction_is_not_read():
    reading = fr.read_flow(_car(), _facts(flow="external", kind="solid-body", openings=()))
    assert reading["symmetry"]["mirror"] == [False, True, False]
    assert "direction" not in reading and "vehicle" not in reading
    assert "kind" not in reading                                     # already a body: nothing overruled


def test_a_whole_wing_wider_than_long_is_mirrored_across_its_span():
    root = _airfoil(0.3, 0.12, 0.04)
    tip = [(0.08 + 0.6 * x, 0.6 * z) for x, z in root]
    half = _loft(root, tip, 1.0)
    other = half.copy()
    other[..., 1] *= -1.0
    reading = fr.read_flow(np.concatenate([half, other[:, ::-1]]), _facts(flow="external", kind="solid-body"))
    assert reading["symmetry"]["mirror"][1]                        # mirrored across its 2 m span, its longest side
    assert "direction" not in reading


def test_an_annulus_as_thick_as_a_blade_row_is_the_fluid_and_its_mouths_are_the_ring_faces():
    hole = [_mouth(1, (0, 0, 0), (-1, 0, 0), 240, kind="ring"), _mouth(2, (0.2, 0, 0), (1, 0, 0), 240, kind="ring", role="outlet")]
    facts = _facts(kind="body-surface", body="pipe_wall", openings=hole)
    _read(_tube(0.12, 0.2, 0.2), facts)
    assert facts["input_kind"] == "fluid-domain" and facts["flow"] == "internal"
    for o in facts["openings"]:
        assert o["kind"] == "annulus" and abs(o["diameter_mm"] - 400) < 25 and o["inner_diameter_mm"] == 240
    assert facts["seed_point_mm"] is not None and 120 < math.hypot(*facts["seed_point_mm"][1:]) < 200


def test_a_short_annulus_is_read_inside_its_own_length():
    hole = [_mouth(1, (0, 0, 0), (-1, 0, 0), 240, kind="ring"), _mouth(2, (0.04, 0, 0), (1, 0, 0), 240, kind="ring", role="outlet")]
    facts = _facts(kind="body-surface", body="pipe_wall", openings=hole)
    _read(_tube(0.12, 0.2, 0.04), facts)
    assert facts["input_kind"] == "fluid-domain"
    assert all(abs(o["diameter_mm"] - 400) < 25 for o in facts["openings"])


def test_a_thin_pipe_wall_stays_a_pipe_wall():
    hole = [_mouth(1, (0, 0, 0), (-1, 0, 0), 240, kind="ring"), _mouth(2, (0.6, 0, 0), (1, 0, 0), 240, kind="ring", role="outlet")]
    facts = _facts(kind="body-surface", body="pipe_wall", openings=hole)
    reading = _read(_tube(0.12, 0.13, 0.6), facts)
    assert "annulus" not in reading and "kind" not in reading
    assert facts["input_kind"] == "body-surface" and [o["diameter_mm"] for o in facts["openings"]] == [240, 240]


def test_the_mouth_a_diffuser_widens_from_into_a_chamber_is_the_inlet():
    # outlet pipe at the low end, then the chamber, then a cone narrowing to the inlet pipe
    body = _revolved([(0.0, 0.0), (0.0, 0.05), (0.2, 0.05), (0.2, 0.3), (0.5, 0.3), (0.5, 0.08),
                      (0.65, 0.05), (0.75, 0.05), (0.75, 0.0)])
    ends = [_mouth(1, (0, 0, 0), (-1, 0, 0), 100), _mouth(2, (0.75, 0, 0), (1, 0, 0), 100, role="outlet")]
    facts = _facts(openings=ends)
    reading = _read(body, facts)
    assert reading["roles"]["inlet"] == 2
    assert {o["id"]: o["role"] for o in facts["openings"]} == {1: "outlet", 2: "inlet"}


def test_a_diffuser_is_a_gentle_cone_not_a_branch_or_a_chamber_wall():
    assert fr.diffuser_behind([1.0, 1.06, 1.12, 1.18, 1.25, 2.4, 3.5])
    assert not fr.diffuser_behind([1.0, 1.0, 1.0, 1.43, 1.73, 1.87, 1.87])                     # a branch into a header
    assert not fr.diffuser_behind([1.0, 1.0, 1.0, 2.5, 3.0])                                   # a pipe into a chamber
    assert not fr.diffuser_behind([1.0, 1.0, 1.0, 1.06, 1.28, 1.51])                           # into a chamber aslant
    assert fr.narrows_behind([1.0, 0.98, 0.92, 0.82, 0.68, 0.5])                                # a reducing bend's wide end


def test_a_taper_is_passed_either_way_so_its_cone_names_no_inlet():
    # a straight reducer: the small end widens gently, the big end narrows gently
    body = _revolved([(0.0, 0.0), (0.0, 0.05), (0.15, 0.05), (0.45, 0.1), (0.6, 0.1), (0.6, 0.0)])
    ends = [_mouth(1, (0, 0, 0), (-1, 0, 0), 100), _mouth(2, (0.6, 0, 0), (1, 0, 0), 200, role="outlet")]
    facts = _facts(openings=ends)
    reading = _read(body, facts)
    assert reading["roles"]["inlet"] is None
    assert {o["id"]: o["role"] for o in facts["openings"]} == {1: "inlet", 2: "outlet"}        # the scout's own


def test_of_equally_wide_openings_the_first_along_their_run_is_the_feed():
    tee = [_mouth(1, (1.0, 0, 0), (1, 0, 0), 100), _mouth(2, (0.0, 0, 0), (-1, 0, 0), 100, role="outlet"),
           _mouth(3, (0.5, 0, 0.4), (0, 0, 1), 80, role="outlet")]
    for o, a in zip(tee, (7854.0, 7854.0, 5027.0)):
        o["area_mm2"] = a
    assert fr.widest_tie(tee) == 2
    tee[0]["area_mm2"] = 7700.0                               # 2% wider: the widest on its own
    assert fr.widest_tie(tee) is None


def test_a_shape_too_small_to_read_says_so():
    assert fr.read_flow(np.zeros((2, 3, 3)), _facts()) == {
        "read": False, "reason": "the skin is too small or too large to read quickly"}


# ------------------------------------------------------------------- a vehicle on its wheels ----
def _wheel(x: float, y: float, r: float = 0.33, w: float = 0.25) -> np.ndarray:
    """A tyre: a closed cylinder across y, standing on z = 0."""
    w_ = _revolved([(0.0, 0.0), (0.0, r), (w, r), (w, 0.0)], axis=1)
    w_[..., 0] += x
    w_[..., 1] += y - w / 2
    w_[..., 2] += r
    return w_


def _road_car(nose_drop: bool = True) -> np.ndarray:
    """A 4.8 m car body standing clear of the floor on four tyres: a long low bonnet at +x when
    nose_drop, else a box with ends alike (a bus)."""
    if nose_drop:
        side = [(0.0, 0.3), (0.0, 1.05), (0.4, 1.1), (1.2, 1.4), (2.6, 1.4), (3.5, 0.95), (4.8, 0.75), (4.8, 0.3)]
    else:
        side = [(0.0, 0.3), (0.0, 1.4), (4.8, 1.4), (4.8, 0.3)]
    body = _loft(side, side, 1.9)
    body[..., 1] -= 0.95
    wheels = [_wheel(x, y) for x in (1.1, 3.9) for y in (-0.8, 0.8)]
    return np.concatenate([body, *wheels])


def _yawed(tris: np.ndarray, degrees: float) -> np.ndarray:
    t = math.radians(degrees)
    rz = np.array([[math.cos(t), -math.sin(t), 0.0], [math.sin(t), math.cos(t), 0.0], [0.0, 0.0, 1.0]])
    return tris @ rz.T


def test_a_car_drawn_yawed_a_few_degrees_is_still_mirrored_left_to_right():
    # (a body drawn turned 2.6 degrees: no plane square to x, y or z mirrors it, its own mirror plane, turned, does)
    skin = fr.read_skin(_yawed(_car(), 2.6))
    sym = fr.symmetry(skin)
    assert not any(sym.mirror)
    assert sym.turned[1] is not None and abs(sym.turned[1] - 2.6) < 0.5


def test_a_part_square_to_its_axes_has_no_turned_mirror():
    sym = fr.symmetry(fr.read_skin(_car()))
    assert sym.mirror[1] and sym.turned == [None, None, None]
    assert "turned" not in sym.as_dict()


