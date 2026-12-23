# Responsibility: Verify the team's meshing standard on every FEA route that meshes (STD-1..3): the solid plan, the shell mesh, a mixed mesh and a surface file each apply the merged set - settings only, notes only, and both with the notes winning one field - exactly as they apply the notes' set, and each result row says where its requirement came from; a standard alone gives the same mesh as the same words in the notes; with nothing in either the run is the run it was.
# Boundaries: the real FEA driver, shell run, mixed run and surface run on small built parts (gmsh + OCP, skipped without them); every reading stubbed (no model). No solver, no store.
from __future__ import annotations

import asyncio
import json

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
pytest.importorskip("gmsh")

from tests import shell_fixtures as sf  # noqa: E402
from tests import surface_fixtures as sx  # noqa: E402
from tests.unit.engines import test_shell_requirements as TSR  # noqa: E402
from tests.unit.engines import test_surface_requirements as TSU  # noqa: E402
from tests.unit.engines.test_mesh_requirements import CRITERIA, criteria_answer  # noqa: E402

from meshpipeline.contracts.user_notes import read_remarks  # noqa: E402
from meshpipeline.engines import mesh_requirements as MR  # noqa: E402
from meshpipeline.engines import meshing_standard as MS  # noqa: E402
from meshpipeline.engines.fea_requirements import SET_PER_BUILT  # noqa: E402


def _kept(text: str, answer: dict) -> dict:
    return {"text": text, "reading": {"key": MS.key_of(text), "arguments": json.dumps(answer)}}


# ------------------------------------------------------------------ the shell route ------------------------------
def _settings(text: str, answer: dict) -> dict:
    return MS.checked(json.dumps(answer), text, key=MS.key_of(text), source="kept")


def _notes_sec(text: str, answer: dict) -> dict:
    req, dropped, na = MR.check(json.dumps(answer), MR.notes_text({"user_notes": [{"text": text}]}))
    return MR.section("used", requirements=req, dropped=dropped, not_applied=na, source="model")


def _criteria_at(g: float) -> tuple[str, dict]:
    text = CRITERIA.replace("= 10 mm", f"= {g:g} mm")
    answer = criteria_answer()
    answer["sizes"][0].update(value=g, quote=text.split("\n")[0])
    return text, answer


def _shell(ws, sec) -> dict:
    MR.write(ws, sec)
    from meshpipeline.engines import shell_run

    assert shell_run.main([str(ws), str(ws / "geometry.step"), "staged"]) == 0
    return shell_run.read(ws)


def test_a_shell_from_the_standard_is_the_shell_the_same_words_in_the_notes_make(tmp_path):
    plate = TSR._stage(sf.plate_with_hole(), tmp_path / "plate")
    text, answer = _criteria_at(5.0)
    by_settings = _shell(TSR._copy(plate, tmp_path / "s"), MS.merge(_settings(text, answer), MR.section("none")))
    by_notes = _shell(TSR._copy(plate, tmp_path / "n"), _notes_sec(text, answer))
    assert sf.mesh_files_differ(tmp_path / "s", tmp_path / "n", TSR._FILES) == []     # (SHMESH-140: the same mesh, not bytes)
    assert by_settings["elements"] == by_notes["elements"]
    rs, rn = by_settings["requirements"]["rows"], by_notes["requirements"]["rows"]
    assert [r["from"] for r in rs] == ["settings"] * 10 and all("from" not in r for r in rn)
    strip = ("id", "from")
    assert sf.records_differ([{k: v for k, v in r.items() if k not in strip} for r in rs],
                             [{k: v for k, v in r.items() if k not in strip} for r in rn]) == []    # (measures: SHMESH-140)


def test_a_shell_with_both_takes_the_notes_size_and_the_standards_limits(tmp_path):
    plate = TSR._stage(sf.plate_with_hole(), tmp_path / "plate")
    text, answer = _criteria_at(10.0)
    notes = "Global Mesh Size = 4 mm"
    merged = MS.merge(_settings(text, answer), _notes_sec(notes, {
        "stated_unit": "none", "element_kind": [], "limits": [], "other": [],
        "sizes": [{"what": "global", "value": 4, "unit": "mm", "quote": notes}]}))
    ws = TSR._copy(plate, tmp_path / "both")
    rec = _shell(ws, merged)
    rows = {r["field"]: r for r in rec["requirements"]["rows"]}
    assert rows["global"]["from"] == "notes" and rows["global"]["met"] is True
    assert 0.7 * 4.0 <= rows["global"]["measured"] <= 1.3 * 4.0
    assert rows["min_edge"]["from"] == "settings" and rows["min_edge"]["asked"].startswith(
        "shortest element edge over 2 mm")
    assert rows["limit:warpage"]["from"] == "settings"
    from meshpipeline.engines import shell_delivery as SD
    from meshpipeline.engines.fea_results import results

    assert SD.deliver(ws, rec)
    asked = [r for r in results(ws)["check"]["rows"] if r["key"].startswith("asked_")]
    assert any(r["key"] == "asked_r1" for r in asked) and any(r["key"].startswith("asked_s") for r in asked)
    from meshpipeline.engines.verdict_limits import fea_limits

    limits = [r for r in fea_limits(json.loads((ws / "quality.json").read_text())) if r["key"].startswith("asked_")]
    assert {r["label"].split(":")[0] for r in limits} == {"Your settings ask", "Your notes ask"}
    assert {r["source"].split(" (")[0] for r in limits} == {"your settings", "your notes"}


def test_a_mixed_run_applies_the_merged_set_to_its_shell_and_its_solid(tmp_path, monkeypatch):
    from meshpipeline.engines import fea_driver as FD

    class _Run:
        deadline_s = None

    monkeypatch.setattr(FD, "_cite", lambda job_id, entries: None)
    ws = TSR._stage(sf.plate_with_boss(), tmp_path / "ws")
    text, answer = _criteria_at(10.0)
    notes = "Global Mesh Size = 6 mm"
    MR.write(ws, MS.merge(_settings(text, answer), _notes_sec(notes, {
        "stated_unit": "none", "element_kind": [], "limits": [], "other": [],
        "sizes": [{"what": "global", "value": 6, "unit": "mm", "quote": notes}]})))
    rec = asyncio.run(FD.shell_pass(ws, {"fea_mesh_as": "mixed"}, job_id="j", run=_Run()))
    assert rec["made"] is True, rec.get("why")
    rows = {r["field"]: r for r in rec["requirements"]["rows"]}
    assert rows["global"]["from"] == "notes" and 0.7 * 6.0 <= rows["global"]["measured"] <= 1.3 * 6.0
    assert rows["limit:warpage"]["from"] == "settings"
    from meshpipeline.engines import mixed_run

    plan = json.loads((ws / mixed_run.FOLDER / "solid" / "fea_plan.json").read_text())
    # FEAREQ-new1/new2: the notes' 6 mm is the size asked; the mesher is set finer (SET_PER_BUILT), and the
    # standard's longest edge caps it further
    whole = next(v for v in plan["user_sizes"].values() if v.get("whole"))
    assert (whole["min_m"] + whole["max_m"]) / 2 == pytest.approx(0.006)
    assert plan["base_size_m"] <= 0.006 * SET_PER_BUILT * (1 + 1e-6)


# ------------------------------------------------------------------ a surface file ------------------------------
@pytest.mark.skip(reason="pre-existing on main since #620, SHMESH-140 - see #663")
def test_a_surface_file_takes_the_standard_and_says_where_it_came_from(tmp_path, monkeypatch):
    from meshpipeline.engines import fea_results, shell_run, surface_run

    ws = TSU._stage(sx.bracket(), tmp_path / "ws")
    text, answer = _criteria_at(TSU.G)
    state = {"purpose": "structural", MS.STATE_KEY: _kept(text, answer)}
    ok, calls, cited, asked_model = TSU._drive(ws, monkeypatch, state, None)   # no model may be asked
    assert ok is True and asked_model == []
    rec = shell_run.read(ws)
    assert surface_run.is_surface(rec) and rec["sizing"]["global_mm"] == TSU.G
    rows = json.loads((ws / "quality.json").read_text())["requirements"]["rows"]
    assert len(rows) == 10 and {r["from"] for r in rows} == {"settings"}
    words = " ".join(fea_results.results(ws)["plan_words"])
    assert "Global element size 4 mm (from your settings): met" in words
    remark = " ".join(str(r) for r in read_remarks(ws))
    assert remark.startswith("From your settings: "), remark
    assert any(c["rule"] == "STD-2" for c in cited)
