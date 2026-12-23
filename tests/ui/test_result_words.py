# Responsibility: Verify the words a finished run says on screen (WORD-tmp rows): a typed ask the mesh missed is never
# said as a pass - the result screen, the run box, the review row and the chat's headline say one count in one wording.
# Boundaries: the console's own modules in a real browser; only pure functions, no network.
from __future__ import annotations

import pytest

pytestmark = pytest.mark.ui


def test_a_typed_ask_missed_reads_the_same_everywhere_and_never_as_a_pass(live):
    out = live.evaluate("""(async () => {
      const O = await import('/static/js/render/outcome.js');
      const { verdictOf } = await import('/static/js/viewer/result_panel.js');
      const { reviewEnd } = await import('/static/js/render/review_row.js');
      const { createRunProgress } = await import('/static/js/render/run_progress.js');
      const asks = {missed: 1, total: 3};
      const data = {pass: true, reviewOutcome: 'asks_not_met', asks, concerns: [], notes: [], findings: []};
      const end = reviewEnd(data, {checks: {bad: []}});
      let t = 0; const m = createRunProgress(() => t);
      m.final({pass: true, asks, totalMs: 540000}, 0);
      const head = (html) => { const d = document.createElement('div'); d.innerHTML = html;
                               return d.querySelector('.oc-head').textContent; };
      return {
        words: [O.asksWords(asks), O.asksWords({missed: 2, total: 0}), O.asksWords({missed: 1, total: 1}),
                O.asksWords({missed: 0, total: 3}), O.asksWords(null)],
        panel: verdictOf({outcome: 'asks_not_met', asks, withNotes: []}),
        panelOld: verdictOf({outcome: 'asks_not_met', asks: null}),
        notes: verdictOf({outcome: 'passed_with_notes', withNotes: ['x']}),
        off: ((concerns) => { const off = O.offWords(concerns); let u = 0; const n = createRunProgress(() => u);
          n.final({pass: true, notes: true, off, totalMs: 540000}, 0);
          return [verdictOf({outcome: 'passed_with_notes', withNotes: concerns}).head, n.view().current,
                  reviewEnd({pass: true, reviewOutcome: 'passed_with_notes', concerns}, {checks: {bad: []}}).verdict,
                  head(O.outcomeHtml('Mesh generation completed successfully.', {notes: true, off})),
                  O.offWords([...concerns, 'Not as planned: growth of the layers 1.2; it came out at 1.14'])]; })(
          ['Not as planned: 1.2 mm on the tube; it came out at 0.79 mm']),
        partly: ((concerns) => { const u = verdictOf({outcome: 'passed_with_notes', withNotes: concerns});
          return [u.head, O.offWords(concerns), reviewEnd({pass: true, reviewOutcome: 'passed_with_notes', concerns}, {checks: {bad: []}}).verdict]; })(
          ['Not everywhere: height of all layers 2.37 mm; lower on 55% of the wall, 0.602 mm at the thinnest (F1)']),
        review: end.verdict,
        box: m.view().current,
        chat: head(O.outcomeHtml('Mesh generation completed successfully.', {asks, notes: false})),
      };
    })()""")
    said = "1 of the 3 things you asked for was not met"
    assert out["words"] == [said, "2 things you asked for were not met", "the one thing you asked for was not met", "", ""]
    assert out["panel"]["cls"] == "pass" and out["panel"]["head"] == f"Delivered, but {said}.", out["panel"]
    assert out["panelOld"]["head"] == "Delivered, but something you asked for was not met.", out["panelOld"]
    assert out["notes"]["head"] == "Delivered with notes.", "our own limits past their mark stay a pass with notes"
    # a number Opus chose that came out otherwise is named in the headline, and is no "passed", no concern and nobody's ask
    named = "not as planned: 1.2 mm on the tube"
    assert out["off"] == ["Delivered. Not as planned: 1.2 mm on the tube; it came out at 0.79 mm.", f"Mesh ready in 9 min, {named}",
                          f"Delivered, {named}.", f"Mesh ready, {named}.", f"{named} and 1 more"], out["off"]
    # one the typical wall has and a share of it has not stays in the list: the headline says "with notes", and never that all matches
    assert out["partly"][:2] == ["Delivered with notes.", ""] and "notes" in out["partly"][2], out["partly"]
    assert out["review"] == f"Delivered, but {said}."
    assert out["box"] == f"Mesh ready in 9 min, but {said}", out["box"]
    assert out["chat"] == f"Mesh ready, but {said}."


def test_a_mesh_not_delivered_says_why_and_its_checks_are_validity_checks(live):
    """Live on dev, 18 Dec: "Not delivered" over "Worst element 0.00976 (limit 0.1)" and "All 6 checks passed". The
    verdict carries the run's reason; the checks are said as validity checks - never a bare "All 6 checks passed"."""
    out = live.evaluate("""(async () => {
      const { reviewHtml } = await import('/static/js/render/review_row.js');
      const facts = [{label: 'Count', why: '664,428 elements'},
                     {label: 'Worst element', why: 'Worst element 0.00976 (limit 0.1; 1 is perfect)'},
                     {label: 'Why', why: '61 elements are under the 0.1 shape limit (worst 0.00976)'}];
      const said = (row) => { const d = document.createElement('div');
        d.innerHTML = reviewHtml({lines: new Map(), state: 'done', ...row}).html;
        return [...d.querySelectorAll('p, li')].map((e) => e.textContent.trim()); };
      const ok = {n: 6, bad: []};
      return {failed: said({verdictWord: 'Not delivered', facts, checks: ok}),
              passed: said({verdictWord: 'Passed', facts, checks: ok}),
              some: said({verdictWord: 'Not delivered', facts: [], checks: {n: 6, bad: ['x', 'y']}}),
              running: said({state: 'running', checks: {n: 3, bad: []}})};
    })()""")
    f = out["failed"]
    assert f[0] == "Not delivered: 61 elements are under the 0.1 shape limit (worst 0.00976)", f
    assert "Valid mesh: 6 of 6 checks passed." in f and not any(t.startswith("All ") for t in f), f
    assert sum("61 elements" in t for t in f) == 1, "the reason is said once, with the verdict"
    assert out["passed"][0] == "Passed" and not any("61 elements" in t for t in out["passed"]), out["passed"]
    assert out["some"][0] == "Not delivered" and "Validity checks: 4 of 6 passed." in out["some"], out["some"]
    assert out["running"][0] == "3 validity checks passed so far.", out["running"]
