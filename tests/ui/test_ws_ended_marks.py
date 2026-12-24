# Responsibility: Verify how a run that is over is marked wherever the console lists it (Areen, 22 Dec: "for when the mesh
#                 is delivered, I only want it to be green or red"): green when it delivered its mesh, red when it made none,
#                 never yellow - in the sidebar, on the Projects page, in a project's menu of runs, in the tree of builds
#                 on the Pipeline and on Compare, in the pipeline's header and in Compare's panel, on every mark of the
#                 chat's run box and at the head of the Viewer's result panel - with what is off in a delivered mesh still
#                 told in words.
# Boundaries: the rows are the server's own (application/projects.group) and the colours the page's computed ones, over
#             the mock layer (?mock=1). Which tone a run gets is tests/unit/api/test_projects_list.py's.
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import assert_clean
from test_heatmap import _fea_solid_payload
from test_projects_ui import _projects_page
from test_result_panel import _open
from test_timeline_truth import ROWS, START, attempt, run
from test_ws_build_ticks import VIS, _part, _tab

from meshpipeline.api.v1.simulation import mesh_kind_of
from meshpipeline.application import projects as P

pytestmark = pytest.mark.ui

OK = {"status": "succeeded", "reviewer_verdict": "passed", "requirement_caveats": [], "purpose": "structural"}
CONCERNS, UNREVIEWED = {**OK, "reviewer_verdict": "failed"}, {**OK, "reviewer_verdict": None}
#: each project: its runs newest first, the theme colour of its mark, the word in its row and what its title says
PROJECTS = {
    "passed": ([("succeeded", OK)], "--ok", "Ready", "Passed"),
    "concerns": ([("succeeded", CONCERNS)], "--ok", "Ready", "Delivered with concerns"),
    "unreviewed": ([("succeeded", UNREVIEWED)], "--ok", "Ready", "Delivered, not reviewed"),
    "failed": ([("failed", None)], "--danger", "Failed", "Failed"),
    "stopped": ([("cancelled", None)], "--text-faint", "Cancelled", "Cancelled"),
    "stopped after a mesh": ([("cancelled", None), ("failed", None), ("succeeded", CONCERNS)], "--ok", "Ready",
                             "Cancelled; an earlier mesh is ready"),
    "running": ([("running", None), ("succeeded", OK)], "--live", "Running", "Running"),
}
#: a build's status (contracts/workspace.BuildStatus), the colour of its mark, and its word
BUILDS = [("passed", "Passed", "--ok"), ("notes", "Delivered with notes", "--ok"), ("concerns", "Delivered with concerns", "--ok"),
          ("not_reviewed", "Delivered, not reviewed", "--ok"), ("not_delivered", "Not delivered", "--danger"),
          ("stopped", "Stopped", "--text-faint")]
#: a run that ended: the API's review_outcome, the header of the chat's run box, its review row, the Viewer's verdict
ASKED = "1 of the 3 things you asked for was not met"
DELIVERED = [("passed", "Mesh ready", "Passed", "Passed."),
             ("passed_with_notes", "Mesh ready, with notes", "Delivered with notes", "Delivered with notes."),
             ("delivered_with_concerns", "Mesh ready, with concerns", "Delivered with concerns", "Delivered with concerns."),
             ("asks_not_met", f"Mesh ready, but {ASKED}", f"Delivered, but {ASKED}", f"Delivered, but {ASKED}."),
             ("review_inconclusive", "Mesh ready, not reviewed", "Not reviewed", "Delivered, not reviewed."),
             ("delivered_not_reviewed", "Mesh ready, not reviewed", "Not reviewed", "Delivered, not reviewed.")]
#: a theme colour as the page computes it
THEME = """(v) => { const e = document.createElement('i'); e.style.color = `var(${v})`; document.body.append(e);
  const c = getComputedStyle(e).color; e.remove(); return c; }"""


def _rows() -> list[dict]:
    now, parts, runs = datetime.now(UTC), [], []
    for i, (name, (ends, *_)) in enumerate(PROJECTS.items()):
        sid, at = uuid.uuid4(), now - timedelta(hours=i + 1)
        parts.append(SimpleNamespace(id=sid, name=name, domain="bracket", file="bracket.step", created_at=at, updated_at=at))
        for k, (status, final) in enumerate(ends):
            t = at - timedelta(minutes=5 * k)
            runs.append(SimpleNamespace(id=uuid.uuid4(), status=status, created_at=t, ended_at=t, current_attempt=1,
                                        failed_reason=None, is_rerun=False, session_id=str(sid), purpose="structural",
                                        final=final, file="bracket.step", label="bracket", build_number=k + 1, build_k=k + 1))
    return P.group(parts, sorted(runs, key=lambda r: r.created_at, reverse=True), kind_of=mesh_kind_of)


def _theme(page, *names) -> list[str]:
    return [page.evaluate(f"({THEME})({json.dumps(n)})") for n in names]


def test_a_finished_project_is_green_or_red_in_the_sidebar_the_list_and_its_menu(page, base_url):
    _projects_page(page, base_url, n=1)
    page.evaluate(f"""(async () => {{ globalThis.__WS_PROJECTS__ = {json.dumps(_rows())};
      const m = await import('/static/js/projects/data.js'); await m.read(); return true; }})()""", timeout=60)
    want = {n: [_theme(page, colour)[0], word, says] for n, (_ends, colour, word, says) in PROJECTS.items()}
    page.wait_for(f"document.querySelectorAll('hexera-projects tbody tr').length > {len(PROJECTS)}", what="the rows")
    rows = page.evaluate("""Object.fromEntries([...document.querySelectorAll('hexera-projects tbody tr')].map((t) => {
      const s = t.querySelector('.status');
      return [t.querySelector('.row-link').textContent, [getComputedStyle(s, '::before').backgroundColor, s.textContent, s.title]]; }))""")
    assert {n: rows[n] for n in want} == want
    side = page.evaluate("""Object.fromEntries([...document.querySelectorAll('hexera-recent .sidebar__run')].map((a) =>
      [a.querySelector('.sidebar__run-title').textContent, [getComputedStyle(a.querySelector('.sidebar__dot')).backgroundColor, a.title]]))""")
    assert {n: side[n] for n in want} == {n: [w[0], f"{n} - {w[2]}"] for n, w in want.items()}
    # a run in the menu wears its own mark: the one that failed stays red over the project's earlier mesh
    page.evaluate("""[...document.querySelectorAll('hexera-projects tbody tr')].find((t) =>
      t.querySelector('.row-link').textContent === 'stopped after a mesh').querySelector('.pj-runs').click(); true""")
    menu = page.evaluate("""[...document.querySelectorAll('.pj-menu .pj-menu-run')].map((a) =>
      [getComputedStyle(a.querySelector('.sidebar__dot')).backgroundColor, a.title])""")
    faint, red, green = _theme(page, "--text-faint", "--danger", "--ok")
    assert menu == [[faint, "Cancelled"], [red, "Failed"], [green, "Delivered with concerns"]]


def test_a_finished_build_is_green_or_red_in_the_tree_the_header_and_compare(live, base_url):
    _part(live, base_url, keep=[1, 2, 3, 4])
    got = {}
    for lot in (BUILDS[:4], BUILDS[2:]):
        live.evaluate(f"""(async () => {{ const w = {json.dumps(lot)};
          window.__part.builds.forEach((b, i) => {{ [b.status, b.status_words] = w[i]; }}); await window.__relist(); return true; }})()""")
        for tab in ("pipeline", "compare"):
            _tab(live, tab, {"builds": [1]} if tab == "pipeline" else None)
            marks = live.evaluate(f"""[...({VIS}).querySelectorAll('.wpl-mesh')].map((r) => [getComputedStyle(r.querySelector('.wpl-tm')).color, r.title])""")
            for (status, word, colour), (seen, said) in zip(lot, marks, strict=True):
                got[tab, status] = seen
                assert seen == _theme(live, colour)[0], (tab, status, said)
                assert tab == "compare" or word.lower().split()[-1] in said.lower(), (tab, status, said)
    assert len(got) == 2 * len(BUILDS)
    # the word beside a build: the pipeline's header, the build's header, the study's rows and Compare's panel
    seen = live.evaluate(f"""(async () => {{
      const F = await import('/static/js/workspace/frame/format.js'), H = await import('/static/js/workspace/builds/header.js');
      const W = await import('/static/js/workspace/studies/words.js'), C = await import('/static/js/workspace/compare/panel.js');
      const out = {{}}, host = document.createElement('div'); document.body.append(host);
      const colour = (html, sel) => {{ host.innerHTML = html; return getComputedStyle(host.querySelector(sel)).color; }};
      for (const [st, words] of {json.dumps([b[:2] for b in BUILDS])}) {{
        const head = colour(`<p>${{H.buildHeaderHtml({{ number: 4, status: st, started_at: new Date().toISOString(), steps: [] }})}}</p>`, '.bh-word');
        const line = colour(`<span class="wpl-status" data-role="${{F.statusRole(st)}}">x</span>`, '.wpl-status');
        const study = colour(`<span class="ws-sw-word ws-st-${{W.statusWords(st)[1]}}">x</span>`, 'span');
        host.innerHTML = ''; C.renderPanel(host, {{ n: 4, label: 'Build 4', name: String, details: {{ status: st, verdict: {{ words }} }} }});
        out[st] = {{ head, line, study, panel: getComputedStyle(host.querySelector('.ws-cmpp-st')).color, said: host.querySelector('.ws-cmpp-st').textContent }};
      }}
      host.remove(); return out; }})()""")
    green, red, amber = _theme(live, "--ok", "--danger", "--warn")
    for status, word, colour in BUILDS:
        s = seen[status]
        assert s["said"] == word, s
        for where in ("head", "line", "study", "panel"):
            assert s[where] != amber, (status, where, s)
            if colour != "--text-faint":
                assert s[where] == (green if colour == "--ok" else red), (status, where, s)
    assert_clean(live, "the marks of builds that are over")


#: every red one element and what is in it paint: its text, fill, rims, shadow and drawn lines, ::before and ::after too
REDS = """(root) => { const red = (c) => { const m = /rgba?\\(([\\d.]+), ([\\d.]+), ([\\d.]+)(?:, ([\\d.]+))?\\)/.exec(c);
    return !!m && (m[4] === undefined || +m[4] > 0) && +m[1] > 90 && +m[1] > 1.6 * Math.max(+m[2], +m[3]); };
  const out = [];
  for (const e of [root, ...root.querySelectorAll('*')]) for (const part of [null, '::before', '::after']) {
    const s = getComputedStyle(e, part); if (part && (s.content === 'none' || s.content === 'normal')) continue;
    for (const c of [s.color, s.backgroundColor, s.borderLeftColor, s.boxShadow, s.stroke, s.fill])
      if (red(c)) out.push([String(e.className.baseVal ?? e.className) + (part || ''), c]); }
  return out; }"""


def test_the_chosen_row_and_step_of_a_good_build_wear_no_red(live, base_url):
    """Red is a failure's: the row of the build on screen, and the step that is open, are told by the page's own calm wash
    and brighter words (a red bar beside the green mark of a good build read as a failure)."""
    _part(live, base_url, keep=[1, 2])
    live.evaluate("""(async () => { window.__part.builds.forEach((b) => { b.status = 'passed'; b.status_words = 'Passed'; });
      await window.__relist(); return true; })()""")
    _tab(live, "pipeline", {"builds": [1]})
    row = f"({VIS}).querySelector('.wpl-row[aria-current=true]')"
    assert live.evaluate(f"({REDS})({row})") == []
    wash = live.evaluate("""(() => { const e = document.createElement('i'); e.style.background = 'var(--selected)'; document.body.append(e);
      const c = getComputedStyle(e).backgroundColor; e.remove(); return c; })()""")
    assert live.evaluate(f"getComputedStyle({row}).backgroundColor") == wash
    live.wait_for("!!document.querySelector('.wpl-step.is-done')", what="the steps")
    live.evaluate("document.querySelector('.wpl-step.is-done').click(); true")
    live.settle(0.4)          # (the ring eases to its colour)
    assert live.evaluate("document.querySelector('.wpl-step.is-on') !== null")
    assert live.evaluate(f"({REDS})(document.querySelector('.wpl-step.is-on .wpl-mk'))") == []
    assert_clean(live, "a chosen row and an open step")


def test_a_finished_run_is_green_or_red_on_every_mark_of_the_chats_run_box(live):
    """The run every row of which fell short on its way: the repair left two defects, the first mesh was sent back, a check
    failed on the second. Delivered, its box is green from the header to the last row, and says all of it in words."""
    events = f"""[{{type:'stage', stage:'repair'}},
      {{type:'note', stage:'repair', text:"2 defects need an engineer's look; meshing your original file", tone:'warn'}},
      {START}{attempt(1, built=True, verdict="FAIL")},{attempt(2, built=True, verdict="FAIL")},
      {{type:'check', stage:'executor', statement:'Worst face non-orthogonality 77.1, limit 70', ok:false}}]"""
    colours = """() => ({ title: document.querySelector('.proc-title').textContent,
      head: getComputedStyle(document.querySelector('.proc-orb')).color,
      rows: [...document.querySelectorAll('#tl .tl-node')].map((n) => { const d = n.querySelector('.tl-dot');
        return [n.querySelector('.nm').textContent, getComputedStyle(d, '::after').color, d.className, n.querySelector('.rr-said').textContent]; }) })"""
    green, red, amber, faint = _theme(live, "--ok", "--danger", "--warn", "--text-faint")
    rows = ["Checking your CAD", *ROWS[1:]]             # (a run with a repair: its first step is the check of the CAD)
    for outcome, title, verdict, _head in DELIVERED:
        got = run(live, f"""play({events}); const during = ({colours})();
          Stage.final({{pass:true, reviewOutcome:'{outcome}', asks:{{missed:1, total:3}}, attempts:2, text:''}});
          return {{during, end: ({colours})()}};""")
        # while it runs, a row that fell short still says so in its mark
        assert amber in [c for _n, c, _m, _s in got["during"]["rows"]], got["during"]
        end = got["end"]
        assert [r[0] for r in end["rows"]] == rows and end["title"] == title, end
        assert end["head"] == green, (outcome, end)
        marks = {n: c for n, c, m, _s in end["rows"] if "skip" not in m}
        assert set(marks) >= {rows[0], rows[1], rows[3], rows[4]} and set(marks.values()) == {green}, (outcome, end)
        said = {n: s for n, _c, _m, s in end["rows"]}
        assert "2 defects need an engineer" in said[rows[0]] and verdict in said[rows[4]], said
        assert "Validity checks: 1 of 2 passed." in said[rows[4]], said
    lost = run(live, f"""play({events}); Stage.final({{pass:false, attempts:2, text:''}}); return ({colours})();""")
    assert lost["title"] == "Run failed" and lost["head"] == red and lost["rows"][4][1] == red, lost
    stopped = run(live, f"""play({events}); Stage.final({{pass:false, cancelled:true, attempts:2, text:''}}); return ({colours})();""")
    assert stopped["title"] == "Run cancelled" and stopped["head"] == faint, stopped
    assert_clean(live, "the run box of runs that are over")


def test_a_delivered_mesh_is_green_at_the_head_of_the_viewers_result_panel(live):
    """Every way a mesh is delivered, and the FEA block's own: the mark is green and the head says what is off. A mesh held
    back is red. An element past the shape limit is told on the real panel, over the real count."""
    fea = {"unmeasured": ({"check": {"outcome": "unmeasured"}}, "Not fully checked."),
           "note": ({"check": {"outcome": "note"}}, "Delivered with notes."),
           "not reviewed": ({"check": {"outcome": "pass"}, "reviewed": False}, "Delivered, not reviewed.")}
    cases = [[o, {"metrics": {"pass": True}, "outcome": o, "asks": {"missed": 1, "total": 3} if o == "asks_not_met" else None}, None, head, "--ok"]
             for o, _t, _v, head in DELIVERED]
    cases += [[n, {"metrics": {"pass": True}, "outcome": "passed"}, block, head, "--ok"] for n, (block, head) in fea.items()]
    cases += [["held back", {"unreviewed": True}, None, "Not signed off.", "--danger"],
              ["another problem", {"outcome": "wrong_problem"}, None, "Failed.", "--danger"],
              ["checks", {"metrics": {"pass": False}, "outcome": "passed"}, None, "Failed.", "--danger"]]
    seen = live.evaluate(f"""(async () => {{
      const {{ verdictOf, verdictHtml }} = await import('/static/js/viewer/result_panel.js');
      const host = document.createElement('div'); host.className = 'v-bar'; document.body.append(host);
      const out = {json.dumps(cases)}.map(([name, opts, fea]) => {{ host.innerHTML = verdictHtml(verdictOf(opts, fea));
        return [name, host.querySelector('.v-title').textContent, getComputedStyle(host.querySelector('.rp-vm')).color,
                getComputedStyle(host.querySelector('.v-title')).color]; }});
      host.remove(); return out; }})()""")
    text = _theme(live, "--text-bright")[0]
    assert seen == [[name, head, _theme(live, colour)[0], text] for name, _o, _f, head, colour in cases]
    surf = _fea_solid_payload()                    # two tetrahedra, one of them far past the shape limit
    surf["fea"] = {"elements": 2, "noun": "elements", "check": {"outcome": "pass", "rows": []}, "through_wall": {}, "hot_spots": []}
    _open(live, "em-shape", surf, {"metrics": {"pass": True}, "outcome": "passed", "files": [], "notes": []})
    head = """(() => { const v = document.querySelector('#viewer-em-shape .rp-verdict'), m = v.querySelector('.rp-vm'), s = getComputedStyle(m);
      return { said: v.innerText.replace(/\\s+/g, ' ').trim(), mark: s.color, shown: s.display !== 'none' && m.getBoundingClientRect().width > 0,
               title: getComputedStyle(v.querySelector('.v-title')).color }; })()"""
    live.wait_for(head + ".said.startsWith('Needs review')", what="the count of elements past the shape limit")
    got = live.evaluate(head)
    assert "past the shape limit, in" in got["said"], got
    assert got["mark"] == _theme(live, "--ok")[0] and got["shown"] and got["title"] == text, got
    assert_clean(live, "the result panel of a delivered mesh")
