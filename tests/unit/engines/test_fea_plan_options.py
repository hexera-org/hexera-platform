# Responsibility: Pin PLAN-fea-22, the stage's sizing (engines/fea_plan_options): the full-rules mesh only (wave 4,
# fea D3: the quicker mesh no run applied is gone), its machine and time, the stage's one-line view of it (also of a
# fact stored with a quicker row), the card cost's reuse of the kept plan (engines/fea_driver.run_plan).
# Boundaries: pure - the plans are stand-ins with the fields the rows read; nothing is measured or meshed.
from __future__ import annotations

import pytest

from meshpipeline.application import fea_check as F
from meshpipeline.engines import fea_driver as FD
from meshpipeline.engines import fea_plan_options as PO


def _plan(elements: int, short: tuple[str, ...] = (), *, at_minimums: bool = False) -> dict:
    zones = [{"id": f"Z{i}", "kind": k, "short": True, "faces": [f"Face_{i}"]} for i, k in enumerate(short)]
    zones.append({"id": "W99", "kind": "wall", "faces": ["Face_99"]})
    return {"estimate": {"elements": elements}, "zones": zones,
            "resolution_short": [f"{z['id']} short" for z in zones if z.get("short")],
            **({"coarsened": {"at_minimums": True}} if at_minimums else {})}


def _options(monkeypatch, full: dict) -> dict:
    calls = []

    def choose(record, surface, diag_m, *, ai=None, **kw):
        calls.append(kw)
        return full
    monkeypatch.setattr(FD, "choose_plan", choose)
    out = PO.options_and_plans({"faces": {}}, None, 0.1)[0]
    # one plan only (wave 4, fea D3: the quicker mesh is gone), the full row not held (RUN-18)
    assert calls == [{"guard": False}]
    return out


def test_the_sizing_is_the_full_mesh_only(monkeypatch):
    # RUN-10 runs a big one on the faster machine; nothing to choose, no quicker mesh planned or kept
    out = _options(monkeypatch, _plan(1_500_000))
    assert set(out) == {"version", "rule", "full"}
    assert out["full"]["machine"] == "c2d-standard-32" and out["full"]["cpus"] == 32 and out["full"]["cores"] == 16
    small = _options(monkeypatch, _plan(100_000))
    assert small["full"]["standard"] is True and small["full"]["cpus"] == 8
    assert not hasattr(PO, "QUICKER") and not hasattr(FD, "could_fit")
    big = _options(monkeypatch, _plan(25_000_000, ("corner",)))
    assert big["full"]["standard"] is False and big["full"]["short_kinds"] == ["corner"]


def _facts(options: dict) -> dict:
    return {F.PLAN_FACT_KEY: {"sized": True, **options}}


def test_the_stage_shows_one_mesh_in_one_line(monkeypatch):
    out = _options(monkeypatch, _plan(25_000_000, ("corner",)))
    view = F.plan_view(_facts(out))
    assert view["state"] == "sized" and view["choice"] is False and view["recommended"] == "full"
    (full,) = view["options"]
    assert full["key"] == "full" and full["label"] == "Full accuracy" and full["recommended"]
    # 25 M needs more memory than the faster machine holds: the memory ladder's machine, told by its cores
    assert "25.0 million elements" in full["words"] and "a 16-core machine" in full["words"]
    # THE TIME, AS IT USUALLY GOES AND ITS UPPER END (Areen, 28 Oct)
    assert "usually about" in full["words"] and ", up to " in full["words"]
    assert view["words"].startswith("About 25.0 million") and view["why"] == ""


def test_a_fact_stored_with_a_quicker_row_shows_only_the_full_mesh():
    # a sizing stored before wave 4 kept a "quicker" row and its recommendation: never shown, never "Also possible"
    old = {"choice": True, "recommended": "quicker", "why": "The quicker mesh ...",
           "full": {"elements": 3_000_000, "standard": False, "cores": 16, "minutes": 30},
           "quicker": {"elements": 900_000, "standard": True, "minutes": 9}}
    view = F.plan_view(_facts(old))
    assert view["choice"] is False and [o["key"] for o in view["options"]] == ["full"]
    assert "quicker" not in str(view).lower() and view["why"] == ""


def test_the_one_line_and_the_other_states(monkeypatch):
    out = _options(monkeypatch, _plan(1_000_000))
    view = F.plan_view(_facts(out))
    assert view["choice"] is False and "on a faster machine (16 cores)" in view["words"]
    # ONE PLAIN LINE (s06, 3 Dec): the count and the time, the machine only when it is not the standard one, no note
    # under it and no retry said
    std = F.plan_view(_facts(_options(monkeypatch, _plan(100_000))))
    assert std["words"].startswith("About ") and "machine" not in std["words"] and std["words"].endswith(".")
    assert std["why"] == "" and "retry" not in std["words"].lower()
    assert F.plan_view({}) is None
    assert F.plan_view({F.PLAN_FACT_KEY: {"sizing": True, "token": "t"}})["state"] == "sizing"
    not_sized = F.plan_view({F.PLAN_FACT_KEY: {"sized": False, "why": "There was no time left"}})
    assert not_sized["state"] == "not_sized" and "the run sizes the mesh itself" in not_sized["words"]
    assert "without waiting for you" in not_sized["words"]


def test_the_time_is_said_as_usually_and_up_to():
    assert PO.minutes_words(30, 60) == "usually about 30 minutes, up to 60 minutes"
    assert PO.minutes_words(45, 200) == "usually about 45 minutes, up to 3.3 hours"
    assert PO.minutes_words(None, 20) == "up to about 20 minutes"
    assert PO.minutes_words(None, 1) == "up to about 1 minute"
    assert PO.minutes_words(20, 20) == "up to about 20 minutes"
    assert PO.minutes_words(5, None) == ""
    # the usual time is the measured whole-run rate; the upper end the part's slow rate (PLAN-fea-13)
    row = PO.row({"faces": {}}, _plan(6_000_000), PO.FULL)
    assert row["usual_minutes"] < row["minutes"]


def _choose_stub(monkeypatch, full: dict, calls: list):
    def choose(record, surface, diag_m, *, ai=None, **_kw):
        calls.append(None)
        return dict(full)
    monkeypatch.setattr(FD, "choose_plan", choose)
    monkeypatch.setattr(FD, "_restate", lambda record, plan: plan)


def test_the_card_cost_plans_the_full_mesh(monkeypatch):
    """The plan card's cost (run_plan) plans the full-accuracy mesh."""
    calls: list = []
    _choose_stub(monkeypatch, _plan(25_000_000), calls)
    plan = FD.run_plan({"faces": {}}, None, 0.1, ceiling_s=1.0, ai=None, kept=None, key="k")
    assert plan["estimate"]["elements"] == 25_000_000 and calls == [None]


def test_the_stages_plans_are_reused_only_for_the_same_solid_and_code(monkeypatch):
    """PLANNED ONCE: the card's cost reuses the full plan the stage kept when it was made for this staged solid and
    code (and the AI changed nothing); otherwise it plans itself."""
    calls: list = []
    _choose_stub(monkeypatch, _plan(25_000_000), calls)
    # (the kept full plan is under RUN-18's size built without asking: one past it is planned again, test_fea_ask_above)
    kept = {"key": "same", "full": _plan(19_000_000)}
    plan = FD.run_plan({"faces": {}}, None, 0.1, ceiling_s=1.0, ai=None, kept=kept, key="same")
    assert calls == [] and plan["estimate"]["elements"] == 19_000_000
    FD.run_plan({"faces": {}}, None, 0.1, ceiling_s=1.0, ai=None, kept=kept, key="other")
    assert calls == [None]
    # an AI decision that changes a size: the stage planned without it, so it is planned again
    calls.clear()
    monkeypatch.setattr(FD, "_ai_changes_nothing", lambda record, ai, diag_m: (False, []))
    used_ai = {"status": "used", "decision": {"zones": {"H1": {"priority": "refine"}}}}
    FD.run_plan({"faces": {}}, None, 0.1, ceiling_s=1.0, ai=used_ai, kept=kept, key="same")
    assert calls == [None]


@pytest.mark.parametrize("asked", ["count", "sizes"])
def test_a_count_or_sizes_the_user_named_set_the_mesh(monkeypatch, asked):
    """PLAN-fea-27/29: the stage's plans were made without the user's own count or sizes, so none is reused - the
    plan is the user's."""
    seen: list = []

    def choose(record, surface, diag_m, *, ai=None, target=None, sizes=None, correction=None, **_kw):
        seen.append({"target": target, "sizes": sizes, "correction": correction})
        return _plan(7_000_000)
    monkeypatch.setattr(FD, "choose_plan", choose)
    kept = {"key": "same", "full": _plan(19_000_000)}
    target = {"elements": 7_000_000, "mode": "about", "source": "ai"} if asked == "count" else None
    sizes = {"Part_1": 0.002} if asked == "sizes" else None
    plan = FD.run_plan({"faces": {}}, None, 0.1, ceiling_s=1.0, ai=None, kept=kept, key="same", target=target,
                       sizes=sizes, correction=1.1)
    assert plan["estimate"]["elements"] == 7_000_000
    assert seen == [{"target": target, "sizes": sizes, "correction": 1.1}]


def test_a_count_the_notes_held_but_nobody_read_plans_the_full_mesh(monkeypatch):
    calls: list = []
    _choose_stub(monkeypatch, _plan(25_000_000), calls)
    plan = FD.run_plan({"faces": {}}, None, 0.1, ceiling_s=1.0, ai=None, kept=None, key="k",
                       target={"unread": True})
    assert plan["estimate"]["elements"] == 25_000_000 and calls == [None]


def test_an_ai_decision_that_changes_nothing_keeps_the_stages_plans():
    record = {"faces": {}}
    assert FD._ai_changes_nothing(record, None, 0.1) == (True, [])
    assert FD._ai_changes_nothing(record, {"status": "skipped"}, 0.1) == (True, [])
    refine = {"status": "used", "decision": {"zones": {"H1": {"priority": "refine"}}}}
    assert FD._ai_changes_nothing(record, refine, 0.1)[0] is False


def test_the_plans_key_is_the_staged_solid_the_answers_and_the_code(tmp_path):
    (tmp_path / "geometry.brep").write_bytes(b"solid A")
    a = PO.plans_key(tmp_path, connection="bonded", gap_joins=True)
    assert a == PO.plans_key(tmp_path, connection="bonded", gap_joins=True)
    assert a != PO.plans_key(tmp_path, connection="contact", gap_joins=True)
    assert a != PO.plans_key(tmp_path, connection="bonded", gap_joins=False)
    (tmp_path / "geometry.brep").write_bytes(b"solid B")
    assert a != PO.plans_key(tmp_path, connection="bonded", gap_joins=True)
    assert PO.kept_plan({"key": "k", "full": {"x": 1}}, "k") == {"x": 1}
    assert PO.kept_plan({"key": "k", "full": {"x": 1}}, "j") is None
    assert PO.kept_plan(None, "k") is None


def test_the_sizing_has_its_own_time_beyond_the_naming(monkeypatch):
    from meshpipeline.application import geometry_check as GC
    monkeypatch.setattr(GC, "naming_limits_for", lambda _s: (600, 900))
    soft, hard = GC.naming_task_limits("s")
    assert soft == 600 + int(PO.BUDGET_S + GC.SIZING_MARGIN_S) and hard == 900 + int(PO.BUDGET_S + GC.SIZING_MARGIN_S)
