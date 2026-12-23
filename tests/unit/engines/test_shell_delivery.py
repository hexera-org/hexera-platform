# Responsibility: Verify SHSTAGE-7, A SHELL RUN DELIVERS THE SHELL: when the user asked for a shell and it was made,
# the FEA driver makes no solid tet mesh beside it; the delivery's records are the shell's (the deck marker, the
# viewer's mesh.msh of plates grouped by mid-face, quality.json), the executor's finalize and gates pass it on its own
# validity, and the result block, the verdict rows and the count line are the shell's - never a solid's elements
# through a wall or SICN. A shell that cannot be made still falls through to the solid, said.
# Boundaries: the real FEA driver and shell run on a small T-joint (a few seconds), the solid mesher faked to record
# any call; no solver run.
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
gmsh = pytest.importorskip("gmsh")

from tests import shell_fixtures as sf  # noqa: E402

from meshpipeline.engines import shell_delivery as SD  # noqa: E402
from meshpipeline.engines import shell_run  # noqa: E402


class _Run:
    deadline_s = None

    async def fence(self, _why):
        return None

    def note_authoring(self):
        pass

    def note_native_run(self, produced_usable_mesh):
        pass

    def outcome(self, produced_deliverable, failure_marker="", exhausted=False):
        return SimpleNamespace(produced_deliverable=produced_deliverable, terminal_value=failure_marker)


def _stage(shape, ws: Path) -> Path:
    ws.mkdir(parents=True, exist_ok=True)
    src = sf.write_step(shape, ws / "upload.step")
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("Geometry.OCCScaling", 0.001)
        gmsh.model.occ.importShapes(str(src))
        gmsh.option.setNumber("Geometry.OCCScaling", 1.0)
        gmsh.model.occ.synchronize()
        gmsh.write(str(ws / "geometry.step"))
    finally:
        gmsh.finalize()
    return ws


def test_a_shells_parts_carry_the_cads_names(tmp_path):
    """Each body by the STEP product name the assembly staging read (assembly.json), Part_k where it has none,
    holding the surfaces of its mid-faces; a mid-face that cannot be traced to its body leaves the mid-faces."""
    (tmp_path / "shell.json").write_text(json.dumps({"mids": [
        {"id": "Mid_1", "body": "Part_1"}, {"id": "Mid_2", "body": "Part_1"}, {"id": "Mid_4", "body": "Part_2"},
        {"id": "Mid_7", "body": "Part_3"}]}))
    (tmp_path / "assembly.json").write_text(json.dumps({"parts": [
        {"id": "Part_1", "name": "base plate"}, {"id": "Part_2", "name": ""}, {"id": "Part_3", "name": "pipe"}]}))
    rec = {"faces": [{"tag": 1, "name": "Mid_1"}, {"tag": 2, "name": "Mid_2"}, {"tag": 3, "name": "Mid_4"},
                     {"tag": 4, "name": "Mid_7"}]}
    assert SD.part_tags(tmp_path, rec) == {"base plate": [1, 2], "Part_2": [3], "pipe": [4]}
    q = SD.quality_of(rec, SD.part_tags(tmp_path, rec))
    assert q["fea"]["part_tags"] == {"base plate": [1, 2], "Part_2": [3], "pipe": [4]}
    assert "free" not in q["groups"]
    (tmp_path / "quality.json").write_text(json.dumps(q))
    from meshpipeline.engines.fea_results import viewer_face_names

    assert viewer_face_names(tmp_path) == {1: "base plate", 2: "base plate", 3: "Part_2", 4: "pipe"}
    # untraceable: the mid-faces themselves, as before
    rec["faces"].append({"tag": 5, "name": "Mid_9"})
    assert SD.part_tags(tmp_path, rec) == {}
    assert "part_tags" not in SD.quality_of(rec, {})["fea"]


def test_the_shell_follows_the_users_count(tmp_path):
    """SHMESH-23 delivered: the count the user named is the shell's, said in its own line (never the solid's
    "built 133,845 - not reached")."""
    ws = _stage(sf.t_joint(), tmp_path / "ws")
    assert shell_run.main([str(ws), str(ws / "geometry.step"), "staged",
                           json.dumps({"elements": 3000, "mode": "about"})]) == 0
    rec = shell_run.read(ws)
    assert rec["made"] and SD.deliver(ws, rec, target={"elements": 3000, "mode": "about"})
    from meshpipeline.engines.fea_results import results

    tgt = results(ws)["target"]
    assert tgt["asked"] == 3000 and tgt["built"] == rec["elements"]
    assert tgt["words"].startswith("Sized to the 3,000 elements you asked for (") or tgt["words"].startswith(
        "Your count (3,000 elements) was already met")
    assert 0.5 * 3000 <= rec["elements"] <= 2.0 * 3000, rec["elements"]


def test_a_surface_is_held_to_a_closer_cover_than_a_solids_estimate():
    """MESH-1c: a surface's cover is measured exactly (0.9); a solid's is against an estimate of its mid-surface
    (0.3). The stamped dome whose main face had no elements (54%) reads short; a thick plate at 65% does not."""
    assert SD.cover_short({"share": 0.54, "of": "surface"})
    assert not SD.cover_short({"share": 0.993, "of": "surface"})
    assert not SD.cover_short({"share": 0.65, "of": "mid-surface"})
    assert SD.cover_short({"share": 0.07, "of": "mid-surface"})
    assert SD.cover_words({"share": 0.54, "of": "surface"}).startswith("This shell covers only 54% of your part: 46%")
    assert SD.cover_words({"share": 1.04, "of": "mid-surface"}) == "The elements cover 100% of your part."
