# Responsibility: Verify NOTE-26's wording and storage the kept shell plan step shares (the C5 knuckle's conversation,
#       26 Nov): the count lines read right, a cost for notes since changed is never kept, where "before" comes from, the
#       stage card's count is asked for once and follows its sizing and standard, the part is measured once per upload,
#       and the saved standard's flow lines are listed once. (The knuckle's solid chain - costed and planned on an FEA
#       solid through stubs of the ownership marker and the stage's sizing - went with wave 13 decision 7: no kept part
#       is sized as a solid; a stage-sized part's count is the shell's or the mix's.)
# Boundaries: no part, no planning, no model: the store and the measurement are faked.
from __future__ import annotations

import json

from meshpipeline.agents.intake import plan_talk as PT
from meshpipeline.application import part_matches as PM
from meshpipeline.application import plan_cost as PC
from meshpipeline.engines import mesh_requirements as MR
from meshpipeline.engines import meshing_standard as MS

GLOBAL = "3mm global cell size"
FACE = "2 mm cell size on this selected face"
HOLES = "make the mesh finer in/around the holes"
#: the team's saved settings on the knuckle's run, with two flow lines that do not apply to a solid
STD = ("Quadratic elements.\nMax element size 6 mm.\nMin element size 0.5 mm.\nGrowth 1.3.\nAspect ratio under 5.\n"
       "Jacobian above 0.6.\n3 boundary layers, growth 1.2.\ny+ around 30.")


def _lim(measure, direction, target, quote):
    return {"measure": measure, "shape": "any", "direction": direction, "target": target, "allowed_percent": 0,
            "outer": 0, "has_outer": False, "quote": quote}


def _standard() -> dict:
    """The standard as a run is dispatched with it, its reading kept at save time (no model asked for it)."""
    args = {"stated_unit": "mm", "other": [],
            "element_kind": [{"what": "quadratic", "value": 0, "quote": "Quadratic elements"}],
            "sizes": [{"what": "max_edge", "value": 6, "unit": "mm", "quote": "Max element size 6 mm"},
                      {"what": "min_edge", "value": 0.5, "unit": "mm", "quote": "Min element size 0.5 mm"},
                      {"what": "growth", "value": 1.3, "unit": "none", "quote": "Growth 1.3"}],
            "limits": [_lim("aspect_ratio", "max", 5, "Aspect ratio under 5"),
                       _lim("jacobian", "min", 0.6, "Jacobian above 0.6")],
            "layers": [{"what": "count", "value": 3, "unit": "none", "quote": "3 boundary layers, growth 1.2"},
                       {"what": "y_plus", "value": 30, "unit": "none", "quote": "y+ around 30"}],
            "applies_to": {"whole": ["any"], "lines": [{"quote": "3 boundary layers, growth 1.2", "kinds": ["cfd"]},
                                                         {"quote": "y+ around 30", "kinds": ["cfd"]}]}}
    return MS.snapshot(STD, {"key": MS.key_of(STD), "arguments": json.dumps(args)})


def test_the_replies_and_count_lines_read_right():
    """The three replies as the code's own sentences say them (no count in them), each count line after it."""
    def view(rows, cost):
        return PM.with_cost({"status": "done", "rows": rows, "unsure": []}, cost)
    whole = PM.whole_or_rest([{"note": "n1", "quote": GLOBAL, "size": "3 mm", "parts": ["Part_1"], "rest": True,
                               "parts_text": PM.REST_OF_PART}])
    c1 = {"before": {"elements": 900_000}, "after": {"elements": 400_000}, "bigger_machine": False}
    v1 = view(whole, c1)
    assert PT.reply_for({"text": GLOBAL}, v1, note_id="n1") == "Done: set 3 mm elements on the whole part."
    assert PT.cost_line(c1) == "That takes it from about 0.9 million to about 0.4 million elements."
    face = {"note": "n2", "quote": FACE, "size": "2 mm", "parts": [], "picked": True,
            "faces": [{"id": "f", "label": "Face 67 · round 92 mm"}], "parts_text": "the face you picked"}
    both = PM.whole_or_rest([*whole, face])
    c2 = {"before": {"elements": 400_000}, "after": {"elements": 420_000}, "bigger_machine": False}
    v2 = view(both, c2)
    assert PT.reply_for({"text": FACE, "faces": face["faces"]}, v2, note_id="n2") == (
        "Done: set 2 mm elements on Face 67 (round 92 mm).")
    assert PT.cost_mine(v2, [face]) is None                 # under a quarter: no count line
    holes = {"note": "n3", "quote": HOLES, "size": "finer", "parts": ["Feature_1"], "parts_text": "4 areas"}
    c3 = {"before": {"elements": 420_000}, "after": {"elements": 857_000}, "bigger_machine": False}
    v3 = view([*both, holes], c3)
    assert "That takes it" not in PT.reply_for({"text": HOLES}, v3, note_id="n3")
    assert PT.cost_line(PT.cost_mine(v3, [holes]) or {}) == (
        "That takes it from about 0.4 million to about 0.9 million elements.")


def test_a_cost_for_notes_since_changed_is_never_kept(monkeypatch):
    store: dict = {}
    monkeypatch.setattr(PM, "_read", lambda sid, name: store.get(name))
    monkeypatch.setattr(PM, "_write", lambda sid, name, payload: store.__setitem__(name, payload))
    store[PM.MATCHES] = {"key": "k2", "status": "reading"}
    assert not PM.keep_cost("s1", "k1", {"after": {"elements": 5}})
    store[PM.MATCHES] = {"key": "k1", "status": "done", "cost_pending": True}
    assert PM.keep_cost("s1", "k1", {"after": {"elements": 5}})
    assert store[PM.MATCHES] == {"key": "k1", "status": "done", "cost": {"after": {"elements": 5}}}


def test_the_saved_lines_for_flow_meshes_are_listed_once():
    """The knuckle's result notes: "3 boundary layers, growth 1.2"; "3 boundary layers, growth 1.2."; ... - one
    saved line twice (once as a setting set aside, once as words for flow meshes)."""
    std = _standard()
    settings = MS.checked(std["reading"]["arguments"], STD, route="fea", key="k", source="kept")
    settings["not_applied"] = [*(settings.get("not_applied") or []), "3 boundary layers, growth 1.2."]
    line = MS.merge(settings, MR.section("none"), route="fea")["standard_not_applied"]
    assert line.count("3 boundary layers") == 1 and line.count("y+ around 30") == 1, line
    assert line.startswith("2 lines of your saved meshing standard are written for flow (CFD) meshes")


def test_where_before_comes_from():
    assert PC.before_of(None) == ("base", None)
    assert PC.before_of({"status": "done", "cost": {"rule": PC.RULE, "status": PC.NOTHING}}) == ("base", None)
    assert PC.before_of({"status": "done", "cost": {"after": {"elements": 5}}}) == ("chained", {"elements": 5})
    kept = PC.inputs({"status": "used"}, None, [])
    assert PC.before_of({"status": "done", "fea_inputs": kept}) == ("planned", kept)
    # a reading kept without what it was read with: planned from its parts reading with the standard alone
    assert PC.before_of({"status": "done", "section": {"status": "none"}}) == (
        "planned", PC.inputs({"status": "none"}, None, []))
    assert not PC.worth_saying({"before": None, "after": {"elements": 9}})


class _Store:
    """The object store, in memory."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def upload_file(self, *, local_path, object_key):
        from pathlib import Path
        self.objects[object_key] = Path(local_path).read_bytes()

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise KeyError(object_key)
        return self.objects[object_key]


def _sized_facts() -> dict:
    """The check's facts with the stage's own sizing (PLAN-fea-22), as the card shows it."""
    from meshpipeline.application import fea_check as FC
    return {FC.PLAN_FACT_KEY: {"version": 1, "rule": "PLAN-fea-22", "sized": True,
                               "full": {"elements": 120_000, "standard": True, "minutes": 2}}}


def test_the_card_count_is_asked_for_once_and_follows_its_sizing_and_standard(monkeypatch):
    from meshpipeline.contracts import object_storage
    store = _Store()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
    facts = _sized_facts()
    assert PC.stand_wanted("s1", facts, _standard())
    assert not PC.stand_wanted("s1", facts, _standard())                 # asked a moment ago
    PC.keep_stand("s1", facts, _standard(), {"side": {"elements": 9}, "row": {"elements": 9}, "ai_args": ""})
    assert PC.stand_for("s1", facts, _standard())["side"]["elements"] == 9
    assert PC.stand_for("s1", facts, None) is None                       # another standard: planned again
    assert PC.stand_for("s1", {}, _standard()) is None                   # not sized


def test_the_part_is_measured_once_for_the_costings_of_one_upload(monkeypatch, tmp_path):
    calls: list = []
    monkeypatch.setattr(PC, "_measure", lambda sid, stored, work: calls.append(1) or ({"faces": {}}, "S", 0.2, "k"))
    monkeypatch.setattr(PC, "_MEASURED", {})
    stored = {"source": {"x": 1}, "facts": {"scale_to_m": 0.001}}
    first = PC._measured("s1", stored, tmp_path)
    first[0]["faces"]["changed"] = True                                  # planning never changes the kept one
    second = PC._measured("s1", stored, tmp_path)
    assert calls == [1] and second[0] == {"faces": {}}
    PC._measured("s1", {**stored, "source": {"x": 2}}, tmp_path)         # another upload: measured again
    assert calls == [1, 1]


def test_nothing_typed_before_is_the_card_count():
    assert PC.nothing_typed(("base", None))
    kept = PC.inputs({"status": "used", "entries": []}, None, [{"id": "n0", "text": "it is cast", "source": "console"}])
    assert PC.nothing_typed(("planned", kept))
    typed = PC.inputs({"status": "used", "entries": [{"ask": "size"}]}, None, [])
    assert not PC.nothing_typed(("planned", typed)) and not PC.nothing_typed(("chained", {"elements": 5}))
