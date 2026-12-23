# Responsibility: A MESH FAMILY'S LEVELS: nothing is meshed before the card's Proceed (Areen, 21 and 22 Dec), the card
#   shows each level's size, the sizes step by the ratio, a later round sizes a level from the real counts of the
#   built meshes, and each level's worker keeps to its planned count.
# Boundaries: no mesher: a fake count law stands for the part (a volume term and a surface term, as a real part's
#   count grows slower than size^-3).
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from tests import _press as press

from meshpipeline.application import study_service as SS
from meshpipeline.application import study_workers as SW
from meshpipeline.application import version_service as VS


def _support():
    name = "_hexera_versions_support"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("test_versions_support.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


S = _support()
SID = S.SID
PLAN = [{"op": "size", "where": ["all"], "size_mm": 4.0}, {"op": "growth", "rate": 1.2}]


def part_cells(h: float, vol: float = 120_000.0, area: float = 30_000.0) -> float:
    """A part whose count grows slower than h^-3: tetrahedra filling the volume plus a surface layer."""
    return 6.0 * vol / h ** 3 + 3.0 * area / h ** 2


def size_of(commands: list[dict]) -> float:
    return next(float(c["size_mm"]) for c in commands if c.get("op") == "size")


def steps(cells: list[float]) -> list[float]:
    return [round((b / a) ** (1 / 3), 4) for a, b in zip(cells, cells[1:])]


@pytest.fixture
def env(monkeypatch, fake_ledger):
    e = S.install(monkeypatch, fake_ledger)
    SS.reset()
    e.study_store = SS.use_memory()
    SS.configure(pusher=lambda *a: None, hooks=lambda *a: None, starter=lambda **k: None,
                 owner=lambda sid: ("u1", None))
    monkeypatch.setattr(VS, "_studies", lambda: SS)
    monkeypatch.setattr(SW, "_store", lambda: e.objects)
    yield e
    SS.reset()


def _round_one(env, study) -> list[list[dict]]:
    workers = env.study_store.rounds(study)[0]["workers"]
    by_role = {w["brief"]["note"].split(":")[0].split(", ")[1]: w for w in workers}
    return [by_role[r]["brief"]["commands"] for r in VS.ROLES]


# ------------------------------------------------------------------------------------------------- the first round
async def test_a_family_on_a_fresh_part_meshes_nothing_before_proceed_and_its_card_shows_the_sizes(env, monkeypatch):
    """THE PIPELINE, step 4: only the card's Proceed starts a mesh. No test mesh, no part read, no count on the card."""
    from meshpipeline.application import engineer_part as EP
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea

    def never(*a, **k):
        raise AssertionError("a mesh or a part read before Proceed")
    monkeypatch.setattr(EP, "talk_part", never)
    monkeypatch.setattr(GmshFea, "build", never)
    started = []
    SS.configure(starter=lambda **k: started.append(k))
    got = await VS.propose_family(SID, ratio=1.3, commands=PLAN, name="Block", cells=8_000)
    rows = dict(got["card"]["rows"])
    assert rows["Coarse"] == "5.2 mm \u00b7 cells known after the build"
    assert rows["Medium"] == "4 mm \u00b7 cells known after the build"
    assert rows["Fine"] == "3.08 mm \u00b7 cells known after the build"
    size = next(v for v in got["form"]["variables"] if v["name"] == "size_mm")
    assert (size["from"], size["to"]) == (pytest.approx(5.2), pytest.approx(4 / 1.3, abs=1e-5))
    assert got["warnings"] == [] and "count_test" not in got
    assert started == [] and env.study_store.rounds(got["study"]) == [] and env.ledger.list_builds(SID) == []
    with press.study(got["study"]):
        await VS.start_family(SID, got["study"])
    assert [size_of(c) for c in _round_one(env, got["study"])] == [pytest.approx(4 * k, rel=1e-5)
                                                                    for k in (1.3, 1.0, 1 / 1.3)]


async def test_a_family_has_no_shell_mode_its_members_are_volume_meshes(env):
    """Wave 12 decision 5 (end_to_end D1): Opus builds no shell, so a family's members are volume meshes - the tool
    offers no "shell" flag and the counts scale in 3D."""
    import inspect
    import json

    from meshpipeline.engineer.ws_tools import versions as T
    assert "shell" not in inspect.signature(VS.propose_family).parameters
    assert '"shell"' not in json.dumps(T.PROPOSE_FAMILY, default=str)
    got = await VS.propose_family(SID, ratio=1.3, commands=PLAN, name="Plate", cells=8_000)
    assert (await VS._family_of(SID, got["study"]))["payload"]["dims"] == 3


# ------------------------------------------------------------------------------------------------- the fix round
def law(commands: list[dict]) -> float:
    """The part with its fix: a local size on F12 adds a band of small elements that grows as that size shrinks."""
    local = [float(c["size_mm"]) for c in commands if c.get("op") == "size" and c.get("where") == ["F12"]]
    return part_cells(size_of(commands)) + (3_000.0 / local[-1] ** 2 if local else 0.0)


def _deliver(env, study, build, extra=(), *, under=0):
    brief = SS.worker_brief(study, build)["brief"]
    done = [*brief["commands"], *extra]
    SW.keep_commands({"id": study}, build, brief["commands"], done)
    env.build(build, facts={**S.CAR_FACTS, "cells": int(law(done)), "under_floor": under, "worst_shape": 0.2},
              files=S.CAR_FILES)


FIX = {"op": "size", "where": ["F12"], "size_mm": 1.0}


@pytest.mark.parametrize("medium_fix", [[], [FIX]], ids=["no fix", "only the medium fixed itself"])
async def test_a_later_round_sizes_each_level_from_the_real_counts(env, medium_fix):
    """A real part's count grows slower than size^-3, so sizes 1.3 apart step under 1.3 in round 1. The next round
    scales each level from its own real count to the count the ratio asks of it, around the medium's real count."""
    got = await VS.propose_family(SID, ratio=1.3, commands=PLAN, name="Shaft", cells=8_000)
    with press.study(got["study"]):
        b = (await VS.start_family(SID, got["study"]))["builds"]
    _deliver(env, got["study"], b["coarse"], under=2)
    _deliver(env, got["study"], b["medium"], medium_fix)
    _deliver(env, got["study"], b["fine"], under=3)
    first = _round_one(env, got["study"])
    real = [int(law(c)) for c in (first[0], [*first[1], *medium_fix], first[2])]
    notes: list[str] = []
    briefs, roles = await VS.family_fix_briefs(SID, got["study"], list(VS.ROLES), notes=notes)
    assert roles == list(VS.ROLES) and notes == []
    now = [size_of(x["commands"]) for x in briefs]
    assert now[1] == pytest.approx(4.0)
    for i, asked in ((0, real[1] / 1.3 ** 3), (2, real[1] * 1.3 ** 3)):
        assert now[i] == pytest.approx(size_of(first[i]) * (real[i] / asked) ** (1 / 3), rel=1e-3)
    if medium_fix:                            # (the fix goes on every level, in the level's own size)
        assert all(any(c.get("where") == ["F12"] for c in x["commands"]) for x in briefs)
    else:
        after = steps([law(x["commands"]) for x in briefs])
        assert all(abs(n - 1.3) < abs(o - 1.3) for n, o in zip(after, steps(real), strict=True)), (steps(real), after)


# ------------------------------------------------------------------------------------- a level keeps to its count
def _level_keeper(planned):
    from types import SimpleNamespace

    from meshpipeline.engineer.session import EngineerSession as E
    lines = [{"id": "A3", "says": "grading", "kind": "needed", "measure": {"what": "growth", "stat": "max"}},
             {"id": "V", "says": "volume within 2 %", "kind": "needed", "measure": {"what": "volume_error"}}]
    first = {"numbers": {"elements": 1_498, "quality": {"under_limit": 0}}, "health": {"inverted": 0.0}}
    band = {"family_cells": planned, "family_band": VS.level_band(1.3)} if planned else {}
    k = SimpleNamespace(role="worker", brief={"mode": "fix", **band},
                        s={"builds": {"b1": first}}, t={"best": "b1", "lines": lines,
                                                         "best_scores": {"A3": 0.0, "V": 0.4}})
    k._nearer_plan = lambda scores, measured: False
    k._worker_fix_gains = lambda rec, scores: E._worker_fix_gains(k, rec, scores)
    k._off_family_step = lambda rec: E._off_family_step(k, rec)
    return k, lambda rec, scores: E._keep_or_undo(k, "b2", rec, scores, {})


@pytest.mark.parametrize(("planned", "cells", "kept"), [
    (1_441, 3_680, False),      # the lab shaft's coarse level: a chamfer size, 2.5 times its planned count
    (1_441, 1_500, True),       # a fix inside the band is kept as before
    (1_441, 1_560, False),      # 8 % over: past the band (5.8 % at 1.3), and further off than the first try (4 %)
    (1_441, 1_524, True),       # 5.8 % over: inside the band the ratio's tolerance gives
    (1_441, 1_585, False),      # +10 %: alone it moves its step 0.042, but its neighbour may move 0.042 the other way
    (1_300, 1_480, True),       # the first try is 15 % off already: a try nearer the plan is kept
    (1_300, 1_580, False),      # ... and one further off is not
    (None, 3_680, True),        # not a family level: the band is not there
])
def test_a_family_levels_try_far_off_its_planned_count_is_not_kept(planned, cells, kept):
    k, keep = _level_keeper(planned)
    rec = {"numbers": {"elements": cells, "quality": {"under_limit": 0}}, "health": {"inverted": 0.0}}
    assert keep(rec, {"A3": 0.0, "V": 0.0}) is kept
    if not kept:
        assert f"off this family level's planned {planned:,}" in rec["not_kept"]["worse_on"][0]


async def test_each_family_levels_brief_carries_its_planned_count_and_the_band(env):
    got = await VS.propose_family(SID, ratio=1.3, commands=PLAN, name="Shaft", cells=8_000)
    with press.study(got["study"]):
        await VS.start_family(SID, got["study"])
    pay = (await VS._family_of(SID, got["study"]))["payload"]
    planned = {m["role"]: m["cells"] for m in pay["plan"]}
    for w in env.study_store.rounds(got["study"])[0]["workers"]:
        role = w["brief"]["note"].split(":")[0].split(", ")[1]
        assert w["brief"]["family_cells"] == planned[role]
        assert w["brief"]["family_band"] == pytest.approx(VS.level_band(1.3), abs=1e-4)
        assert "keep it within 5.8%" in w["brief"]["note"]
