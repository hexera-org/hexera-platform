# Responsibility: Verify what a user reads of A FIX, in a real browser and on every route: its row says its name beside its number, what
#   was wrong, why this fix and what came of it, whole at every width; a fix at work says the first two at once; its line leads
#   back to the step it is for, which is marked as stopped with one line why, never grey; the panel has the same four in order and
#   the settings folded away in plain words. And that a run without a repair shows no check and no repair, while one with it says
#   what the repair does, in the pipeline and in the chat's box.
# Boundaries: the shipped views over the server's own graphs (application/build_graph), made as tests/unit/workspace/
#   test_build_graph_fixes makes them. What the graph holds is tested there; how Opus is made to say it in tests/unit/engineer.
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from conftest import assert_clean
from test_ws_pipeline_v3 import setup, steps
from test_ws_step_panel import mount_node
from test_ws_step_panel import setup as panels

_ROOT = str(Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests.unit.workspace import build_graph_records as R  # noqa: E402
from tests.unit.workspace import test_build_graph_fixes as F  # noqa: E402

from meshpipeline.contracts.fix_words import MOST  # noqa: E402

pytestmark = pytest.mark.ui

#: words as long as they may be: nothing of them is cut anywhere
LONGEST = {k: ("the wall at the rib's foot crosses its own other side there " * 9)[:n].strip() for k, n in MOST.items()}
#: the pipeline's own width beside the chat and the tree of builds, on a page 1280, 1440 and 1920 px wide
WIDTHS = (600, 700, 985)
CUT = """[...document.querySelectorAll('#t-host .wpl-step.is-told :is(.wpl-line,.wpl-fixname,.wpl-name), #t-host .wpl-stop')]
  .filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline' || e.scrollHeight > e.clientHeight + 2 && getComputedStyle(e).display !== 'inline')
  .map((e) => e.textContent)"""


def _run(route: str, state: str, words: dict | None = None) -> dict:
    """The graph of a run of `route` whose first build stopped, with one fix: "running", "not_solved" or "solved"."""
    engine, controls, keys, step_words, raw, _step, _line = F.ROUTES[route]
    said = words or F.WORDS
    first = F._stopped(1, engine, controls, keys, step_words, raw)
    fixed = [*controls, {"id": "C9", "op": "fix_wall", "how": "size", "size_mm": 0.5, "faces": ["F9"], "base": "b1", "note": said["why"],
                         "asked": {"how": "size", "size_mm": 0.5}}]
    if state == "running":
        return F._graph([first], building={"build": "b2", "engine": engine, "fix": said, "controls": fixed, "started_at": R.at(140)})
    if state == "not_solved":
        return F._graph([first, F._stopped(2, engine, fixed, keys, step_words, raw, fix=said)])
    return F._graph([first, F._build(2, engine, fixed, F.WHOLE[engine], fix=said, elements=1000)], "passed", delivered="b2")


def _fix(live) -> dict:
    return live.evaluate("""(() => { const li = document.querySelector('#t-host .wpl-step[data-node^="fix"]');
      return { head: [...li.querySelector('.wpl-n').children].map((e) => e.className.split(' ')[0] + ':' + e.textContent),
               lines: [...li.querySelectorAll('.wpl-line:not(.wpl-came)')].map((e) => e.textContent),
               came: (li.querySelector('.wpl-came') || {}).textContent || '', mark: li.querySelector('.wpl-mk').className }; })()""")


@pytest.mark.parametrize("route", F.ROUTES)
def test_a_fix_says_what_was_wrong_and_why_at_once_and_then_what_came_of_it(live, route):
    step, line = F.ROUTES[route][5:]
    loop = "[...document.querySelectorAll('#t-host .wpl-loop')].map((e) => [e.dataset.from, e.dataset.to])"
    for state, mark, at, came in (("running", "is-run", "is-stop", ""), ("not_solved", "is-tried", "is-stop", "Not solved"),
                                  ("solved", "is-done", "is-done", "Solved")):
        g = _run(route, state)
        setup(live, graph=g, builds=[{"number": 1, "status": g["status"]}])
        got, by = _fix(live), {s["id"]: s for s in steps(live)}
        assert got["head"][:2] == ["wpl-name:Fix 1", f"wpl-fixname:{F.WORDS['name']}"], got
        assert got["lines"] == [F.WORDS["wrong"], F.WORDS["why"]], (state, got)
        assert got["came"].split(" \u00b7 ")[0] == came and (not came or len(got["came"]) > len(came)), (state, got)
        assert mark in got["mark"] and at in by[step]["mark"], (state, got["mark"], by[step]["mark"])
        # (nobody asked for a repair: neither it nor its check is a step)
        assert not {"check", "repair"} & set(by) and [s["id"] for s in steps(live)][:2] == ["cad", "surface"]
        assert live.evaluate(loop) == [["fix:b2", step]], state
        # the step says where it stopped for as long as it stands stopped; none of the mesher's settings is in the fix's row
        assert (line in by[step]["lines"]) == (state != "solved"), by[step]
        assert "F9" not in str(got) and "base" not in str(got)
    assert_clean(live, "a fix's row")


@pytest.mark.parametrize("width", WIDTHS)
def test_no_word_of_a_fix_is_cut_at_any_width(live, width):
    g = _run("hex core, wall", "not_solved", LONGEST)
    setup(live, graph=g, builds=[{"number": 1, "status": "building"}])
    live.evaluate(f"document.getElementById('t-host').style.width = '{width}px'; new Promise((r) => setTimeout(r, 200))")
    got = _fix(live)
    assert got["lines"] == [LONGEST["wrong"], LONGEST["why"]] and got["head"][1] == f"wpl-fixname:{LONGEST['name']}"
    assert live.evaluate(CUT) == []
    # and the row has room for all of it: it ends before the next step begins
    assert live.evaluate("""(() => { const all = [...document.querySelectorAll('#t-host .wpl-step')], li = document.querySelector('#t-host .wpl-step[data-node^="fix"]');
      const next = all[all.indexOf(li) + 1], end = Math.max(...[...li.querySelectorAll('.wpl-line')].map((e) => e.getBoundingClientRect().bottom));
      return !next || end <= next.getBoundingClientRect().top; })()""")


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("route", ["solid, surface", "thin part", "snappy, layers", "hex core, cells", "wrap"])
def test_the_rows_read_in_time_and_none_contradicts_another(live, route, width):
    """What a reader sees of a run whose last fix was not taken: the review stands before the fix it asked for, the count beside
    Quality is the last review's, and the one thing still open is named there, whole."""
    for mended in (False, True):
        g = F.story(route, mended)
        setup(live, graph=g, builds=[{"number": 1, "status": g["status"]}])
        live.evaluate(f"document.getElementById('t-host').style.width = '{width}px'; new Promise((r) => setTimeout(r, 200))")
        got = steps(live)
        assert [s["id"] for s in got][-3:] == ["review", "fix:b4", "review:last"]
        by, off = {s["id"]: s for s in got}, F.MISSES[F.ROUTES[route][0]][1]
        miss = f"{off['says']}: {off['much']}"                  # ("limit 70 degrees, built 75.7 degrees": never a number alone)
        count, taken = ("3 of 3 pass", "After Fix 3") if mended else ("2 of 3 pass", "After Fix 2")
        assert by["quality"]["key"] == [count] and taken in by["quality"]["lines"]
        assert by["review:last"]["told"] == f"{taken} \u00b7 {count}" and by["review"]["told"] == "After Fix 2"
        still = [x for x in by["review:last"]["lines"] if x.startswith("Still open: ")]
        assert (not still) is mended and all(miss in x for x in still), by["review:last"]
        came = live.evaluate("""document.querySelector('#t-host .wpl-step[data-node="fix:b4"] .wpl-came b').textContent""")
        assert came == ("Solved" if mended else "Not solved")
        # the header says no more than those rows do, and nothing of all this is cut off
        head = live.evaluate("""(() => { const s = document.querySelector('#t-host .wpl-status'); return [s.textContent, s.title]; })()""")
        assert head[0] == ("Passed" if mended else "Delivered with concerns") and (miss in head[1]) is not mended, head
        assert live.evaluate(CUT) == []
    assert_clean(live, "a run with a review between its fixes")


def test_the_panel_says_the_same_four_and_folds_the_settings_away(live):
    panels(live)
    for state in ("running", "not_solved", "solved"):
        node = next(n for n in _run("hex core, wall", state)["nodes"] if n["kind"] == "fix")
        got = mount_node(live, "build_graph", node)
        open_ = [s for s in got["secs"] if s not in got["folded"]]
        four = ["What was wrong", "Why this fix", "What changed", "Result"][:3 if state == "running" else 4]
        assert [s for s in open_ if s in four] == four, (state, got["secs"])
        shown = live.evaluate("""(() => { const p = document.querySelector('#sp-host .sp').cloneNode(true);
          p.querySelectorAll('.sp-more').forEach((e) => e.remove()); return p.textContent; })()""")
        assert F.WORDS["wrong"] in shown and F.WORDS["why"] in shown and not got["open"]
        # a mesher's setting is nothing to read there; it is under Details, and in words
        for raw in ("F9", "base", "0.5 mm", "fix_wall"):
            assert raw not in shown, (raw, shown)
        assert "0.5 mm" in got["text"] and "fix_wall" not in got["text"], got["text"]
    assert_clean(live, "a fix's panel")


def test_a_run_with_a_repair_says_what_the_repair_does_and_never_that_it_checks_cells(live):
    rows = [F._build(1, "hexcore", [F.SIZE], F.WHOLE["hexcore"], elements=900)]
    g = F.BG.graph_of({"number": 1, "status": "passed", "started_at": R.iso(0), "ended_at": R.iso(900)},
                      trace={"builds": rows, "decisions": [], "cad": R.trace()["cad"], "done": True, "delivered": "b1"}, events=[],
                      check=R.CHECK, repair=R.REPAIR_ON)
    setup(live, graph=g, builds=[{"number": 1, "status": "passed"}])
    got = steps(live)
    assert [s["id"] for s in got][:4] == ["cad", "check", "repair", "surface"]
    words = " ".join(str(s) for s in got[1:3])
    assert "cells" not in words and "geometry is clean" not in words, json.dumps(got[1:3])
