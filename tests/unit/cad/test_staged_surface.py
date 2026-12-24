# Responsibility: Verify that a run stages its part without a picture of it, and that its surface in triangles is drawn once, when
#   somebody asks, as finely and in the same unit as ever (cad/staged_surface.py).
# Boundaries: small parts made here (tests/unit/engineer/synthetic_parts); the CAD kernel is the real one; no network.
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from tests import surface_fixtures as sx
from tests._geometry_support import interpretation_ref, source_ref
from tests.unit.engineer import synthetic_parts as SP

from meshpipeline.cad import staged_surface as SS
from meshpipeline.cad import staging
from meshpipeline.contracts.geometry_source import MaterializedGeometry
from meshpipeline.contracts.geometry_units import LengthUnit
from meshpipeline.sandbox import safe_exec


def _wing(folder: Path) -> Path:
    from meshpipeline.cad.scout import read_cad
    return Path(sx.write_step(read_cad(SP.wing(folder, chord=100, span=200)), folder / "wing.step"))


def _geometry(path: Path) -> MaterializedGeometry:
    ref = source_ref(filename=path.name, local_file=path)
    return MaterializedGeometry(ref=ref, local_path=path,
                                interpretation=interpretation_ref(geometry_source_id=ref.source_id, unit=LengthUnit.millimetre))


@pytest.fixture
def programs(monkeypatch):
    """The programs that drew a surface."""
    made, real = [], safe_exec.run_guarded

    def run(args, **kw):
        if "meshpipeline.cad.staged_surface" in args:
            made.append(list(args))
        return real(args, **kw)
    monkeypatch.setattr(safe_exec, "run_guarded", run)
    return made


def _extent(stl: Path) -> np.ndarray:
    from meshpipeline.cad.stl_io import read_stl_triangles
    pts = np.asarray(read_stl_triangles(stl)).reshape(-1, 3)
    return pts.max(axis=0) - pts.min(axis=0)


@pytest.mark.parametrize("engine", ["gmsh", "bodyfit", "snappy", "cfmesh", "netgen"])
def test_a_part_is_staged_without_a_picture_and_drawn_once_when_asked(tmp_path, programs, engine):
    cad = _wing(tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    staging.stage_part(_geometry(cad), ws, engine=engine)
    assert SS.staged(ws) and not SS.path(ws).exists() and not programs
    with ThreadPoolExecutor(4) as four:                     # (who asks meanwhile waits for the one drawing)
        assert {str(p) for p in four.map(SS.drawn, [ws] * 4)} == {str(ws / "input.stl")}
    assert len(programs) == 1 and SS.drawn(ws).is_file() and len(programs) == 1
    assert max(_extent(ws / "input.stl")) == pytest.approx(0.2, rel=0.01)          # (metres)
    assert not [p for p in ws.iterdir() if p.name.startswith(".drawing")]


def test_the_drawing_is_as_fine_as_the_staging_drew_it(tmp_path):
    from meshpipeline.cad.cad_tessellate import tessellate_to_stl
    cad = _wing(tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    geometry = _geometry(cad)
    staging.stage_part(geometry, ws, engine="bodyfit")
    tessellate_to_stl(cad, tmp_path / "before.stl", prepared=staging.staged_surface(geometry, tmp_path / "before.stl").consumed)
    assert SS.drawn(ws).read_bytes() == (tmp_path / "before.stl").read_bytes()


def test_an_uploaded_triangle_file_is_its_own_surface(tmp_path, programs):
    from meshpipeline.cad.cad_tessellate import draw
    draw(_wing(tmp_path), tmp_path / "part.stl", 1.0)
    ws = tmp_path / "ws"
    ws.mkdir()
    staging.stage_part(_geometry(tmp_path / "part.stl"), ws, engine="bodyfit")
    was = SS.path(ws).read_bytes()
    assert SS.staged(ws) and SS.source(ws) is None
    assert SS.drawn(ws).read_bytes() == was and not programs


def test_nothing_staged_is_no_surface_and_no_error(tmp_path, programs):
    assert not SS.staged(tmp_path) and not SS.drawn(tmp_path).exists() and not programs


def test_a_cad_that_cannot_be_drawn_says_why_and_leaves_nothing_behind(tmp_path):
    (tmp_path / "geometry.step").write_text("not a STEP file")
    with pytest.raises(RuntimeError, match="could not be drawn in triangles"):
        SS.drawn(tmp_path)
    assert not (tmp_path / "input.stl").exists() and not [p for p in tmp_path.iterdir() if p.name.startswith(".drawing")]


def test_the_step_is_said_while_it_is_drawn(tmp_path, monkeypatch):
    from meshpipeline.contracts import mesh_progress
    from meshpipeline.contracts.narration import stage_words
    said = []
    monkeypatch.setattr(mesh_progress, "report", said.append)
    ws = tmp_path / "ws"
    ws.mkdir()
    staging.stage_part(_geometry(_wing(tmp_path)), ws, engine="bodyfit")
    SS.drawn(ws)
    SS.drawn(ws)
    assert [s["key"] for s in said] == ["drawing"]
    assert stage_words("drawing") == ("read", "Drawing your part's surface in triangles")


def test_a_drawing_between_the_builds_is_a_line_the_user_reads_and_no_step_of_a_build(tmp_path):
    """A flow's plan draws the surface before its mesher is listened to: that line went nowhere (23 Dec)."""
    import asyncio

    from meshpipeline.contracts import mesh_progress
    lines, steps = [], []

    class Page:
        async def anarrate(self, kind, line, **kw):
            lines.append((kind, line, kw.get("op_id")))

        async def amesh_stage(self, key, label, **kw):
            steps.append(key)

    async def run():
        sink = mesh_progress.narrating(lambda: Page(), asyncio.get_running_loop(), op_prefix="between:1")
        with mesh_progress.relaying(sink):
            await asyncio.to_thread(mesh_progress.report, SS.STEP)
            await asyncio.to_thread(mesh_progress.beat)
            with mesh_progress.relayed(Page(), tmp_path / "builds" / "b1", 1):
                await asyncio.to_thread(mesh_progress.report, {"key": "surface", "label": "surface"})
                await asyncio.to_thread(mesh_progress.settle)
        await asyncio.sleep(0.05)
    asyncio.run(run())
    assert lines[0] == ("read", "Drawing your part's surface in triangles", "between:1:1")
    assert steps == ["surface"] and len(lines) == 2


def test_a_drawing_that_fails_late_in_a_run_is_told_and_never_lost(tmp_path):
    """The readers of the surface ask for it where the run is by then: what stopped the kernel goes on to Opus from there."""
    from types import SimpleNamespace

    from meshpipeline.engines import fea_engineer, region_check
    from meshpipeline.engines.bodyfit import region_sanity
    (tmp_path / "bodyfit_input.step").write_text("no CAD")
    (tmp_path / "bodyfit_cad.json").write_text('{"file": "bodyfit_input.step", "to_metres": 0.001}')
    ctx = SimpleNamespace(workspace=str(tmp_path), intake_patches=[{"name": "in", "type": "inlet"}])
    kept = region_check._mouth_kept(ctx, [{"name": "in", "ratio": 0.4}])
    assert kept[0]["ratio"] == 0.4 and "could not be drawn in triangles" in kept[0]["mouth"]
    with pytest.raises(RuntimeError, match="could not be drawn in triangles"):
        region_sanity.check(tmp_path, {}, {}, {})
    box, why = fea_engineer._box_apart(tmp_path / "bodyfit_input.step", 1000.0, tmp_path / "work")
    assert box is None and why.startswith("; nor was its size: ")
