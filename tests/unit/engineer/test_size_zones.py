# Responsibility: Prove a fine zone starts, ends and is measured as asked: a region in space and a grading from regions carried out by gmsh and growing back smoothly, a size formula read before the build and told to gmsh in words its reader takes, and a size measured where it was asked, by volume or area, without the places asked finer.
# Boundaries: small shapes and lattices made here; the roller race run of 22 Dec (three rebuilds, a false "not met") is what each case stands for.
# Collaborates with: meshpipeline.engineer.gmsh_sizes, .formula, .asked_places, .mesh_facts, .size_rows, .acceptance, .session.
from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from tests.unit.engineer import test_asked_places as ASKED

from meshpipeline.engineer import asked_places as AP
from meshpipeline.engineer import formula as FM
from meshpipeline.engineer import session as S

BODY, BOX, ZONE = ASKED.BODY, ASKED.BOX, 1.0
_facts, _mesh, plain = ASKED._facts, ASKED._mesh, ASKED.plain


def _against(C, H, ref, asked, plain):
    """How the mesh came out against `asked(distance outside the region)`, in bands of distance: 1 is as the plain cube does."""
    d = AP.outside(ref, C)
    bands = [(d <= 0)] + [(d > a) & (d <= a + 1.0) for a in range(12)]
    return [float((H[b] / asked(d[b])).mean() / (plain / BODY)) for b in bands]


def test_a_regions_size_grows_out_at_the_growth_rate_and_never_jumps_at_its_edge(plain):
    C, H, _W, applied, _ = _mesh([{"id": "C1", "op": "size", "where": ["all"], "size_mm": BODY},
                                  {"id": "C2", "op": "size", "where": [BOX], "size_mm": ZONE}])
    # (1 mm in the zone, 0.3 mm more a mm; it was at the body's 4 mm within two elements)
    got = _against(C, H, BOX, lambda d: np.minimum(ZONE + 0.3 * d, BODY), plain)
    assert got == pytest.approx([1.0] * len(got), abs=0.2), got
    assert "growing back to the 4 mm around it over 10 mm (1.3x per element)" in applied[1]["note"]


def test_a_grading_from_regions_is_carried_out_and_grows_on_past_its_end(plain):
    ball = {"sphere": [8, 8, 8, 3]}
    C, H, _W, applied, _ = _mesh([{"id": "C1", "op": "size", "where": ["all"], "size_mm": BODY},
                                  {"id": "C2", "op": "graded_size", "from": [BOX, ball], "near_mm": 1.0, "far_mm": 1.6,
                                   "over_mm": 3.0}])
    row = applied[1]
    assert row["done"] and row["note"].startswith("1 mm at the box region, the sphere region growing to 1.6 mm 3 mm away, then "
                                                  "growing back to the 4 mm around it"), row
    other = AP.outside(ball, C)
    for ref, away in ((BOX, other > 8), (ball, AP.outside(BOX, C) > 8)):
        got = _against(C[away], H[away], ref, lambda d: np.where(d < 3, 1 + 0.2 * d, np.minimum(1.6 + 0.3 * (d - 3), BODY)), plain)
        assert got[:7] == pytest.approx([1.0] * 7, abs=0.25), got


def test_a_grading_from_nothing_is_still_said_as_that():
    assert not _mesh([{"id": "C1", "op": "graded_size", "from": ["P9"], "near_mm": 1, "far_mm": 4, "over_mm": 9}])[3][0]["done"]


# ------------------------------------------------------------------------------------------------- the formula
def test_every_function_reads_the_same_in_gmsh_as_here_and_none_ends_it():
    """gmsh's own reader works out each one: a line of 1 mm gets ten elements where its worth is the one worked out here,
    twenty where it is not - and the process is still there (fmod, pow, atan2, "2^-1" ended it)."""
    pytest.importorskip("gmsh")
    worked = ["-2^2", "2^-1*4", "3*-x*0+7", "fmod(-7.3,2)", "mod(-7.3,2)", "-7.3 % 2", "Pow(2,3)", "atan2(-1,-2)", "atan2(1,-2)",
              "hypot(3,4)", "int(-2.7)", "round(2.5)", "sign(-3)", "sign(0)", "sum(1,2,3)", "min(4,2,3)", "MAX(4,2,9)", "abs(-3)",
              "Fabs(-3)", "sqrt(2)", "exp(1)", "log(7)", "log10(50)", "sin(1)", "cos(1)", "tan(1)", "asin(0.3)", "acos(0.3)",
              "atan(3)", "sinh(1)", "cosh(1)", "tanh(1)", "floor(-2.5)", "ceil(2.1)", "trunc(-2.7)", "step(0)", "step(-1)", "1e-3*1e5",
              "pi/2", "x*0+1.5"]
    assert {n.split("(")[0].lower() for n in worked if "(" in n} >= set(FM.FUNCTIONS)
    asks = [f"0.05+0.05*step(1e-6-abs({FM.for_gmsh(w)}-({FM.for_gmsh(repr(float(FM.evaluate(w, [[0.5, 0, 0]])[0])))})))" for w in worked]
    code = ("import gmsh, sys, json\nasks = json.loads(sys.stdin.read())\ngmsh.initialize(['-noenv'])\n"
            "gmsh.option.setNumber('General.Terminal', 0)\nfor o in ('ExtendFromBoundary','FromPoints','FromCurvature'):\n"
            "    gmsh.option.setNumber('Mesh.MeshSize'+o, 0)\nfor a in asks:\n    gmsh.model.add('m')\n"
            "    gmsh.model.occ.addLine(gmsh.model.occ.addPoint(0,0,0), gmsh.model.occ.addPoint(1,0,0))\n"
            "    gmsh.model.occ.synchronize()\n    f = gmsh.model.mesh.field.add('MathEval')\n"
            "    gmsh.model.mesh.field.setString(f, 'F', a)\n    gmsh.model.mesh.field.setAsBackgroundMesh(f)\n"
            "    gmsh.model.mesh.generate(1)\n    print(len(gmsh.model.mesh.getElementsByType(1)[0]), flush=True)\n    gmsh.model.remove()\n")
    import json
    run = subprocess.run([sys.executable, "-c", code], input=json.dumps(asks), capture_output=True, text=True, timeout=120)
    got = [int(x) for x in run.stdout.split()]
    assert len(got) == len(worked), f"gmsh ended at {worked[len(got)]!r}"
    assert not [w for w, n in zip(worked, got, strict=True) if n != 10]


def test_a_formula_that_does_not_read_or_gives_no_size_is_refused_before_the_build():
    assert "no function lerp" in FM.check("lerp(x, 1)") and "takes 2" in FM.check("fmod(x)")
    assert FM.check("0.5 + 2.5*Fabs(y-100)/100") == "" and "only x, y, z" in FM.check("x.real")
    P = [[x, 0, 0] for x in np.linspace(0, 100, 101)]
    with pytest.raises(FM.FormulaError, match="above 0"):
        FM.on_part("x - 20", P)
    got = FM.on_part("0.5 + 0.1*x", P)
    assert got["finest"] == {"mm": 0.5, "at_mm": [0.0, 0.0, 0.0]} and got["coarsest"]["mm"] == 10.5
    assert got["fastest_change"]["times_per_element"] == pytest.approx(1.105, abs=0.01)
    assert FM.on_part("0.5 + 5*step(x-50)", P)["fastest_change"]["times_per_element"] == 11.0


def test_the_stretch_a_grading_grows_on_over_is_left_out_with_it():
    g = np.arange(0.5, 40, 1.0)
    C = np.array(np.meshgrid(g, g, g, indexing="ij")).reshape(3, -1).T
    ctl = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": BODY},
           {"id": "C2", "op": "graded_size", "from": [BOX], "near_mm": 1.0, "far_mm": 1.6, "over_mm": 3.0}]
    d = AP.outside(BOX, C)
    H = np.where(d < 3, 1 + 0.2 * d, np.minimum(1.6 + 0.3 * (d - 3), BODY))
    got = _facts(C, H, None, ctl).size_where_asked(["all"], BODY)
    left = 100.0 * float(np.mean(H ** 3 * (H < BODY * 0.95)) / np.mean(H ** 3))
    assert got["mm"] == BODY and got["left_out_pct"] == pytest.approx(left, abs=1.0) and got["p10"] >= BODY * 0.94


# --------------------------------------------------------------------------------- said to Opus as it sets a zone
def _session(tmp_path) -> S.EngineerSession:
    s = S.EngineerSession(tmp_path / "run", purpose="fea", routes={}, engineer=None, checker=None)
    pts = np.array([[x, 0.0, 0.0] for x in np.linspace(0, 100, 50)])
    s._ensure_scene = lambda: SimpleNamespace(diag=100.0, facts={}, exists=lambda r: r in ("all", "P1", "F1"),
                                              surface_points=lambda refs=None: pts)
    s._route = lambda: SimpleNamespace(defaults=lambda sc: {"growth": {"rate": 1.3}})
    s.s["said"] = ["4 mm in the body, 1 mm at the contacts"]
    s.t = {"warnings": [], "mode": "turn"}
    return s


def _said(quote):
    return {"from": "user", "quote": quote}


def test_setting_a_zone_says_how_it_ends_and_what_changes_that(tmp_path):
    s = _session(tmp_path)
    assert "past_its_edge" not in s._t_set_size({"where": ["all"], "size_mm": 4.0, "sources": {"size_mm": _said("4 mm")}}, None)
    got = s._t_set_size({"where": [BOX], "size_mm": 1.0, "sources": {"size_mm": _said("1 mm")}}, None)
    assert got["past_its_edge"].startswith("it grows 1.3x per element, back to the body's 4 mm 10 mm away.")
    assert "set_growth" in got["past_its_edge"] and "set_graded_size" in got["past_its_edge"]


def test_a_formula_is_measured_on_the_part_when_it_is_set(tmp_path):
    s = _session(tmp_path)
    how = {"expression": {"from": "derived", "how": "1 mm at x = 0"}}
    got = s._t_set_expression_size({"expression": "1 + 0.03*x", "sources": how}, None)
    assert got["on_the_part"]["finest"]["mm"] == 1.0 and got["on_the_part"]["coarsest"]["mm"] == 4.0
    assert "above 0" in s._t_set_expression_size({"expression": "x - 50", "sources": how}, None)["refused"][0]
    assert "no function" in s._t_set_expression_size({"expression": "blend(x, 1)", "sources": how}, None)["refused"][0]
    assert len(s.s["controls"]) == 1
