# Responsibility: The distance to the CAD never costs the mesh: its drawing is bounded before it is made, whatever the part, the chord or the unit, and its process dies alone.
from __future__ import annotations

import json
import sys
import time

import numpy as np
import pytest

from meshpipeline.engines import cad_fidelity as CF
from meshpipeline.render import cad_distance as CD
from meshpipeline.render import surface_extras as SX

GB = 2 ** 30


def _law(monkeypatch, *, count, weight):
    """Drawings that are only counted: `count(chord)` triangles, `weight(chord)` bytes. The chords asked, in order."""
    asked: list[float] = []

    def drawn(_shape, chord):
        asked.append(chord)
        return CF.Surface(np.zeros((3, 3)), np.zeros((int(count(chord)), 3), np.int64)), int(weight(chord))
    monkeypatch.setattr(CF, "_weighed", drawn)
    return asked


@pytest.mark.parametrize("count, weight", [
    (lambda c: 20 / c, lambda c: 1500 * 20 / c),                                     # a ball: as its chords, kilobytes each
    (lambda c: 60 / c ** 0.5, lambda c: 10 * (60 / c ** 0.5) ** 2),                  # a cylinder: long thin ones, squared
    (lambda c: 5000 + 20 / c, lambda c: 0.02 * (20 / c) ** 2),                       # many flat faces and one round
])
def test_no_drawing_is_begun_that_takes_more_than_there_is(monkeypatch, count, weight):
    """22 Dec: drawn first and counted after, a chord a thousand times too fine filled the worker's 16 GB."""
    asked = _law(monkeypatch, count=count, weight=weight)
    _s, chord = CF.drawn_within(None, 1e-9, size=1.0, most=3_000_000, room_bytes=2 * GB)
    assert max(map(weight, asked)) <= 2 * GB and max(map(count, asked)) <= 3_000_000 * 1.001
    assert chord == asked[-1] == min(asked) and len(asked) < 12
    # ...and what can be had is had: half of one of the two is used at least
    assert max(weight(chord / 2) / GB, count(chord / 2) / 1.5e6) > 1


def test_a_chord_that_can_be_had_is_the_one_asked(monkeypatch):
    _law(monkeypatch, count=lambda c: 20 / c, weight=lambda c: 1500 * 20 / c)
    assert CF.drawn_within(None, 1e-4, size=1.0, most=3_000_000, room_bytes=2 * GB)[1] == 1e-4
    assert CF.drawn_within(None, 0.5, size=1.0, most=3_000_000, room_bytes=2 * GB)[1] == 0.5


def test_a_real_part_asked_a_thousand_times_too_fine_stays_small():
    pytest.importorskip("OCP")
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
    for shape, size in ((BRepPrimAPI_MakeSphere(50.0).Shape(), 173.0), (BRepPrimAPI_MakeCylinder(50.0, 100.0).Shape(), 173.0)):
        t = time.monotonic()
        room = 128 * 2 ** 20
        s, chord = CF.drawn_within(shape, 5e-6, size=size, most=3_000_000, room_bytes=room)
        assert s.n and chord > 5e-6 and time.monotonic() - t < 60
        CF._brep_drawn(shape, size)                             # (its own drawing let go)
        assert CF._weighed(shape, chord)[1] < 2 * room


def test_memory_the_process_let_go_hides_nothing_of_what_a_drawing_takes():
    """400 MB of small blocks freed before the drawing, the last one held so that the allocator keeps them all: a ball was then
    drawn eight times finer than in a fresh process, and took 490 MB of the 128 there were."""
    pytest.importorskip("OCP")
    import ctypes

    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
    libc, room = ctypes.CDLL("libc.so.6"), 128 * 2 ** 20
    libc.malloc.restype, libc.malloc.argtypes, libc.free.argtypes = ctypes.c_void_p, [ctypes.c_size_t], [ctypes.c_void_p]
    held = [libc.malloc(400) for _ in range(1_000_000)]
    for block in held[:-1]:
        libc.free(block)
    shape = BRepPrimAPI_MakeSphere(50.0).Shape()
    _s, chord = CF.drawn_within(shape, 5e-6, size=173.0, most=3_000_000, room_bytes=room)
    CF._brep_drawn(shape, 173.0)                                # (its own drawing let go)
    took = CF._weighed(shape, chord)[1]
    libc.free(held[-1])
    assert took < 2 * room


@pytest.mark.parametrize("scale", [1000.0, 1 / 0.0254])
def test_one_part_in_two_units_is_drawn_alike(tmp_path, monkeypatch, scale):
    pytest.importorskip("OCP")
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.StlAPI import StlAPI_Writer
    r, length = 0.02, 0.1
    metres = BRepPrimAPI_MakeCylinder(r, length).Shape()
    BRepMesh_IncrementalMesh(metres, r / 100)
    assert StlAPI_Writer().Write(metres, str(tmp_path / "input.stl"))
    (tmp_path / "geometry.step").write_text("the upload")
    got = []
    for k in (1.0, scale):
        monkeypatch.setattr(CF, "_read_shape", lambda _p, k=k: BRepPrimAPI_MakeCylinder(r * k, length * k).Shape())
        got.append(SX._drawn_solid(tmp_path / "geometry.step", 2e-6, size_m=0.108, room_bytes=GB))
    (a, chord_a), (b, chord_b) = got
    assert chord_a == pytest.approx(2e-6) and chord_b == pytest.approx(chord_a)
    assert a.n == pytest.approx(b.n, rel=0.02) and np.ptp(a.points, axis=0) == pytest.approx(np.ptp(b.points, axis=0), rel=1e-6)


# ------------------------------------------------------------------------------------------------ a process of its own ----
def _part(tmp_path):
    pytest.importorskip("OCP")
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepTools import BRepTools
    assert BRepTools.Write_s(BRepPrimAPI_MakeCylinder(0.02, 0.1).Shape(), str(tmp_path / "geometry.brep"))
    th = np.linspace(0, 2 * np.pi, 200, endpoint=False)
    return np.c_[0.0199 * np.cos(th), 0.0199 * np.sin(th), np.full(200, 0.05)]


def test_the_distance_from_its_own_process_is_the_same(tmp_path):
    c = _part(tmp_path)
    here, info = SX.cad_gaps(c, tmp_path, cell_m=0.002, room_bytes=GB)
    apart, said = CD.measured(c, tmp_path, flow="", cell_m=0.002)
    assert np.array_equal(here, apart) and said == info and np.allclose(apart, 0.1, rtol=0.02)


def _ends(tmp_path, monkeypatch, how: str):
    prog = tmp_path / "python"
    prog.write_text(f"#!/bin/sh\n{how}\n")
    prog.chmod(0o755)
    monkeypatch.setattr(CD.sys, "executable", str(prog))


@pytest.mark.parametrize("how, words", [("kill -9 $$", "for want of memory"), ("kill -11 $$", "ended with -11"),
                                        ("exit 3", "ended with 3")])
def test_its_death_costs_the_distance_alone(tmp_path, monkeypatch, how, words):
    _ends(tmp_path, monkeypatch, how)
    gaps, info = CD.measured(np.zeros((5, 3)), tmp_path, flow="external", cell_m=0.001)
    assert np.isnan(gaps).all() and len(gaps) == 5
    assert words in info["not_measured"] and "The mesh is not affected." in info["not_measured"]


def test_a_process_past_its_memory_is_stopped_and_told(tmp_path, monkeypatch):
    eats = tmp_path / "eats.py"
    eats.write_text("import os, sys, time\nopen(sys.argv[3] + '/pid', 'w').write(str(os.getpid()))\n"
                    "held = []\nwhile True:\n    held.append(bytearray(50_000_000))\n    time.sleep(0.05)\n")
    _ends(tmp_path, monkeypatch, f'exec {sys.executable} {eats} "$@"')
    monkeypatch.setattr("meshpipeline.engines.cfd_exports.free_bytes", lambda: 0.6 * GB)
    t = time.monotonic()
    _gaps, info = CD.measured(np.zeros((5, 3)), tmp_path, flow="external", cell_m=0.001)
    assert "more than the 0.3 GB of memory" in info["not_measured"] and time.monotonic() - t < 60


def test_a_distance_that_did_not_come_is_told_and_the_rest_stands(tmp_path, monkeypatch):
    from tests.unit.workspace.test_measures_surface_extras import _case, _resp

    from meshpipeline.render import face_quality as FQ
    from meshpipeline.render import plot_spreads as PS
    from meshpipeline.render.mesh_report import mesh_report_html
    pm = _case(tmp_path)
    whole = _resp(pm)
    FQ.attach_quality_fields(whole, pm, non_ortho_limit=70.0)
    _ends(tmp_path, monkeypatch, "kill -9 $$")
    resp = _resp(pm)
    FQ.attach_quality_fields(resp, pm, non_ortho_limit=70.0)
    got, had = resp["quality_fields"], whole["quality_fields"]
    line = got[SX.NOT_MEASURED]["cad_gap_mm"]
    assert "want of memory" in line and SX.NOT_MEASURED not in had
    assert got["metrics"] == had["metrics"] and got["patches"].keys() == had["patches"].keys()
    assert {"size", "first_layer_mm", "layers"} <= set(got[SX.WS_METRICS]) and "cad_gap_mm" not in got[SX.WS_METRICS]
    assert PS.spreads_of(resp)["note"] == line and PS.spreads_of(whole)["note"] == ""
    assert line in mesh_report_html({"surface": json.loads(json.dumps(resp))})
