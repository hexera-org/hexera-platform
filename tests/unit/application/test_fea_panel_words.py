# Responsibility: Verify the few words the FEA stage's sleek panel shows in one line: the CAD check ("No problem found", "2 problems:
# meshing goes ahead", "Not a closed solid") - the CAD repair's own inspection (application/intake_cad_check) - with its
# full words kept for the fold under it, the panel's title (an assembly is named after its file, never after its
# first body), and what a shell leaves out in a few words (the full sentence kept for the tooltip).
# Boundaries: pure over facts and summaries built here; nothing is stored, no CAD is read.
from __future__ import annotations

from meshpipeline.application import fea_check as F
from meshpipeline.application import intake_cad_check as ICC
from meshpipeline.cad.fea_assembly import FACT_KEY as ASM_KEY
from meshpipeline.cad.fea_measure import FACT_KEY

CLEAN = {"clean": True, "summary": "The geometry is clean."}
CHECKED_CLEAN = ICC.view({"status": "clean", "defects": []})


def _asm(n: int = 3, suspects: list | None = None, **extra) -> dict:
    parts = [{"id": f"Part_{k}", "name": f"Bracket {k}"} for k in range(1, n + 1)]
    return {"solids": n, "source_format": "step", "validity": dict(CLEAN), ICC.FACT_KEY: dict(CHECKED_CLEAN),
            FACT_KEY: {ASM_KEY: {"parts": parts, "interfaces": []}, "suspects": suspects or []}, **extra}


def test_a_clean_part_is_one_word_with_nothing_to_open():
    v = F.fea_view({"solids": 1, "source_format": "step", "validity": dict(CLEAN), ICC.FACT_KEY: dict(CHECKED_CLEAN)})
    assert v["clean_short"] == "No problem found" and v["clean_details"] == []


def test_the_repairs_problems_are_counted_in_one_line_and_their_words_open_under_it():
    found = ICC.view({"status": "repairable", "defects": [
        {"code": "self_intersection", "severity": "error", "count": 2, "entities": ["face:4", "face:9"]}]})
    v = F.fea_view({**_asm(3), ICC.FACT_KEY: found})
    assert v["clean_short"] == "2 problems: meshing goes ahead"
    assert any("faces 4 and 9" in d for d in v["clean_details"])
    assert F.TRY_ANYWAY not in v["clean_details"]           # the line already says meshing goes ahead
    assert v["clean_summary"]                                # the long words are still served whole


def test_an_unconfirmed_crossing_stays_quiet_and_a_fold_is_still_said():
    # one measure's crossing was the old check's false alarm; a fold (a knife edge) is a measured angle the
    # repair finds nothing in, so the stage still says it (fea_check._suspects)
    sus = [{"kind": "self_overlap", "body": 1, "faces": ["Face_1"]}]
    v = F.fea_view(_asm(3, sus))
    assert v["clean_short"] == "No problem found" and v["clean_details"] == []
    v = F.fea_view(_asm(3, sus + [{"kind": "fold", "body": 3, "faces": ["Face_2"]}]))
    assert "paper-thin fold" in v["clean_short"] and "self-crossing" not in v["clean_short"]
    assert v["clean_details"] and not any("Part_1" in d or "Face_1" in d for d in v["clean_details"])


def test_a_part_the_check_could_not_judge_says_so():
    v = F.fea_view({"solids": 1, "source_format": "step", "validity": {"kind": "unchecked"}})
    assert v["clean_short"] == "Not checked" and v["clean_details"]


def test_an_assembly_is_titled_by_its_file_and_a_single_part_leaves_the_title_to_its_name():
    assert F.fea_view(_asm(11, file_name="frame assembly"))["title"] == "frame assembly"
    assert F.fea_view(_asm(11))["title"] == ""               # no file name: the stage says "Your part"
    single = F.fea_view({"solids": 1, "source_format": "step", "validity": dict(CLEAN), "file_name": "bracket v2"})
    assert single["title"] == ""                            # a single part keeps its own name


