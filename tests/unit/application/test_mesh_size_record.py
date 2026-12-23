# Responsibility: Verify RUN-19's size record: every delivered mesh's record and message say its cells, the machine it
# was built on and - on a plan RUN-18 sized - what the part needs, whether or not the plan was held under it.
# Boundaries: final_result's record and words over a plain quality record and workspace; cell_need's record writer.
from __future__ import annotations

import json

import pytest

from meshpipeline.application.final_result import (
    FINAL_RESULT_SCHEMA_VERSION,
    FinalResult,
    RunOutcome,
    TerminalStatus,
    mesh_size_record,
    render_message,
    with_mesh_size,
)
from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.engines import cell_need as CN


def _fr(rec: dict) -> FinalResult:
    fr = FinalResult(schema_version=FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                     status=TerminalStatus.succeeded, engine="snappy", purpose="external_cfd", executor_success=True)
    return with_mesh_size(fr, rec)


def test_a_delivery_says_its_cells_and_what_the_part_needs(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    CN.write_need(ws, base_cells=17_600_000, thin=None, limit=20_000_000, theirs=False)
    q = {"cells": 15_230_000, "cell_need": CN.read_need(ws)}
    rec = mesh_size_record(RunOutcome(executor_success=True, quality=q), str(ws))
    assert rec["cells"] == 15_230_000 and rec["machine_type"] == "cloud_run"
    assert rec["needs_cells"] == 17_600_000 and rec["held"] is False and rec["built_to_cells"] == 20_000_000
    assert "thin_plan" not in rec            # no thin parts planned
    text = render_message(_fr(rec))
    # WORD-tmp7: a built count in full digits, as the result panel says it: one figure for one count (RESULT-1)
    assert "Size: 15,230,000 cells." in text and "machine" not in text
    assert "This part needs about 18 million cells for a good mesh." in text
    # the record survives the round trip the job API takes
    assert FinalResult.from_dict(_fr(rec).to_dict()).mesh_size == rec


def test_a_vm_build_records_its_machine_and_a_held_plan_leaves_the_need_to_its_note(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / MM.MACHINE_FILE).write_text(json.dumps({"where": "gce", "machine": "n2-highmem-16", "cpus": 16}))
    from meshpipeline.engines.thin_body import FILE as THIN
    (ws / THIN).write_text(json.dumps({"wall_cell_m": 0.00313, "thinnest_mm": 1.37, "across_at_thinnest": 1.75,
                                       "levels": [2], "held": False, "cells": 9_000_000, "knife_triangles": 4}))
    q = {"cells": 20_000_000, "cell_need": {"need": 44_000_000, "limit": 20_000_000, "held": True, "words": "x"}}
    rec = mesh_size_record(RunOutcome(executor_success=True, quality=q), str(ws))
    assert rec["machine_type"] == "n2-highmem-16"
    # the thin parts' plan as asked rides in the record (not the message), beside the CAD check's figures
    assert rec["thin_plan"] == {"wall_cell_m": 0.00313, "thinnest_mm": 1.37, "across_at_thinnest": 1.75,
                                "levels": [2], "held": False, "cells": 9_000_000}
    text = render_message(_fr(rec))
    assert "Size: 20,000,000 cells." in text
    assert "needs about" not in text          # the held plan's own note (PART_NEEDS_MORE) says it


def test_no_record_without_a_validated_counted_mesh():
    assert mesh_size_record(RunOutcome(executor_success=False, quality={"cells": 5}), "") == {}
    assert mesh_size_record(RunOutcome(executor_success=True, quality={}), "") == {}


def test_a_base_only_plan_past_the_limit_is_recorded_held(tmp_path):
    CN.write_need(tmp_path, base_cells=30_000_000, thin=None, limit=20_000_000, theirs=False)
    rec = CN.read_need(tmp_path)
    assert rec["held"] is True and rec["need"] == 30_000_000
    assert rec["words"].startswith("A good mesh of this part needs about 30 million cells")


@pytest.mark.parametrize(("kinds", "order", "said"), [
    ({"tetrahedra": 900}, 2, "Quadratic tetrahedra (10-node)"), ({"tetrahedra": 900}, 1, "Linear tetrahedra (4-node)"),
    ({"triangles": 3, "quads": 1041}, 2, "Quadratic quads and triangles"), ({"quads": 1041}, 1, "Linear quads (4-node)"),
    ({"hexahedra": 64}, 2, "Quadratic hexahedra"), ({"tetrahedra": 50, "hexahedra": 900, "pyramids": 20}, 1, "Linear hexahedra, tetrahedra and pyramids"),
    ({"quads": 800, "triangles": 20, "tetrahedra": 90}, 1, "Quads, tetrahedra and triangles"), ({}, 2, "FEA mesh")])
def test_an_fea_mesh_of_opus_is_named_by_the_elements_counted_in_it(kinds, order, said):
    """22 Dec: a 2D mesh of quads was told as "tetrahedra", from the route that built it."""
    from types import SimpleNamespace

    from meshpipeline.application.final_result import mesh_size_record
    for q in ({"fea": {"made_by": "engineer", "plane": {"kinds": kinds}}}, {"fea": {"made_by": "engineer"}, "engineer": {"panel": {"kinds": kinds}}}):
        got = mesh_size_record(SimpleNamespace(executor_success=True, quality={"cells": 1044, "element_order": order, **q}, purpose="fea"), None)
        assert got["engine_words"] == said and got["noun"] == "elements"
