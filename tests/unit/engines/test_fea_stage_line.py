"""The FEA adapter's live stage line: the step it is on, named for the live line, and re-noted while it lasts."""
from __future__ import annotations

import json
import time

from meshpipeline.engines import mesher_stage
from meshpipeline.engines.gmsh import fea_adapter


def test_the_live_line_names_the_fea_step(tmp_path):
    (tmp_path / "gmshfea.log").write_text("Info : Meshing 3D...\n")
    fea_adapter.note_stage(tmp_path, "volume", "filling the solid with elements")
    st = mesher_stage.read_stage(tmp_path)
    assert st == {"key": "volume", "label": "filling the solid with elements", "tool": "gmshfea"}
    assert json.loads((tmp_path / fea_adapter.STAGE_FILE).read_text())["key"] == "volume"


def test_the_ticker_renotes_its_step_and_stops(tmp_path):
    t = fea_adapter.Ticker(tmp_path, every_s=0.1)
    t.start("writing", "writing the solver files")
    first = (tmp_path / fea_adapter.STAGE_FILE).stat().st_mtime_ns
    time.sleep(0.5)
    assert (tmp_path / fea_adapter.STAGE_FILE).stat().st_mtime_ns != first
    t.stop()
    last = (tmp_path / fea_adapter.STAGE_FILE).stat().st_mtime_ns
    time.sleep(0.3)
    assert (tmp_path / fea_adapter.STAGE_FILE).stat().st_mtime_ns == last
