# Responsibility: The console's projects asks in a real browser (19 Dec): every button shows it was pressed, the part's
#                 dropdown opens over the chat and renames the project for good, the Projects page has one row per
#                 project with its runs in a dropdown, its search keeps up with typing, and a user reads "Projects".
# Boundaries: ?mock=1 pages only (the mock layer answers /api/v1/projects); the server side is
#             tests/unit/api/test_projects_list.py. UI_SHOTS_DIR, when set, keeps a screenshot of each state.
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

REPO = Path(__file__).parents[2]

# the Projects page as the console draws it: its sheets (legacy-styles.tsx), the sidebar's recent projects and the list,
# on the mock layer's answers plus `n` generated projects of 1-4 runs each. Every question about the list is kept in
# globalThis.ASKED; `first` runs before the lists do (a test's own answers), `until` is what the page then waits for
_PAGE = """(async () => {
  const m = await import('/static/js/api/mock_workspace.js'); await m.ready;
  for (const s of ["dashboard.css", "projects.css", "press.css"]) {
    if (document.querySelector(`link[href$="/${s}"]`)) continue;
    const l = document.createElement("link"); l.rel = "stylesheet"; l.href = `/static/css/${s}`;
    document.head.append(l);
    await new Promise((r) => { l.onload = r; l.onerror = r; });
  }
  const now = Date.now(), iso = (min) => new Date(now - min * 60000).toISOString();
  const kinds = [["FEA solid", "fea_bracket"], ["CFD internal", "manifold"], ["Shell", "door_panel"], ["CFD external", "mirror"]];
  globalThis.__WS_PROJECTS__ = Array.from({ length: %(n)d }, (_, i) => {
    const [kw, base] = kinds[i %% kinds.length];
    const n = 1 + (i %% 4), sid = `p-${i}`;
    const runs = Array.from({ length: n }, (_, k) => ({ id: `job-${i}-${k}`, status: "succeeded", tone: "ok",
      status_words: "Ready", verdict: "Passed", kind_words: kw, created_at: iso(60 * (i + 1) + k * 7),
      build_number: n - k, build_name: `Build ${n - k}`, is_rerun: false }));
    const title = `${base.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase())} ${i}`;
    return { id: sid, session_id: sid, title, name: null, file: `${base}_${i}.step`, created_at: iso(60 * (i + 1) + 40),
      updated_at: runs[0].created_at, status: "succeeded", tone: "ok", status_words: "Ready", verdict: "Passed",
      kind_words: kw, latest_run_id: runs[0].id, run_count: n, runs };
  });
  globalThis.ASKED = [];
  const plain = globalThis.fetch;
  globalThis.fetch = (u, o) => {
    if (/\\/projects(\\?|$)/.test(String(u))) {
      const q = new URL(u, location.href).searchParams;
      ASKED.push({ limit: Number(q.get("limit")) || null, before: q.get("before"), q: q.get("q"), at: performance.now(),
                   etag: ((o && o.headers) || {})["If-None-Match"] || "" });
    }
    return plain(u, o);
  };
  %(first)s
  await import("/static/js/projects/elements.js");
  document.body.className = "";
  document.body.innerHTML = `<div class="shell"><aside class="sidebar"><hexera-recent limit="8" runs-href="/runs"></hexera-recent></aside>
    <main class="main"><div class="page page--wide"><div class="page__head"><div><h1 class="page__title">Projects</h1></div></div>
    <hexera-projects runs-href="/runs"></hexera-projects></div></main></div>`;
  const el = document.querySelector("hexera-projects");
  const until = () => %(until)s;
  for (let i = 0; i < 400 && !until(); i++) await new Promise((r) => setTimeout(r, 25));
  return el.querySelectorAll("tbody tr").length;
})()"""


def _shot(page, name: str) -> None:
    """Keep a picture of the page when UI_SHOTS_DIR is set (the report's screenshots); a no-op otherwise."""
    where = os.environ.get("UI_SHOTS_DIR")
    if not where:
        return
    page.settle(0.2)
    data = page._send("Page.captureScreenshot", {"format": "png"})["data"]
    Path(where).mkdir(parents=True, exist_ok=True)
    (Path(where) / f"{name}.png").write_bytes(base64.b64decode(data))


def _mock(page, base_url):
    page.open(f"{base_url}/ui?mock=1", ready="document.getElementById('stage').children.length > 0")
    assert page.evaluate("(async () => { const m = await import('/static/js/api/mock_workspace.js'); await m.ready; "
                         "return !!m.installed(); })()"), "the mock layer did not install"


def _projects_page(page, base_url, n: int = 300, first: str = "", until: str = "el.querySelector('tbody tr')") -> int:
    _mock(page, base_url)
    rows = page.evaluate(_PAGE % {"n": n, "first": first, "until": until}, timeout=60)
    if "tbody tr" in until:
        page.wait_for("document.querySelectorAll('hexera-recent .sidebar__run').length > 0", what="the recent projects")
    return rows


#: the page's clock `n` times as fast, so a minute of patience is a second or two of the test
_FAST = """{ const n = %d, late = globalThis.setTimeout, now = Date.now.bind(Date), t0 = now();
  globalThis.setTimeout = (f, ms, ...a) => late(f, (ms || 0) / n, ...a);
  Date.now = () => t0 + (now() - t0) * n; }"""


def _demo(page, base_url):
    page.open(f"{base_url}/ui?mock=1", ready="document.getElementById('stage').children.length > 0")
    page.evaluate("localStorage.clear()")
    page.open(f"{base_url}/ui?mock=1", ready="document.getElementById('stage').children.length > 0")
    page.wait_for("document.documentElement.dataset.wsDemo === 'ready'", timeout=90, what="the demo part")
    page.wait_for("!!document.querySelector('#workbench > .ws-top .ws-cr-part')", timeout=60, what="the part's name")


def _centre(page, selector: str) -> tuple[float, float]:
    r = page.evaluate(f"(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect(); "
                      f"return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
    return r[0], r[1]


def _pressed_look(page, selector: str) -> dict:
    return page.evaluate(f"""(() => {{ const el = document.querySelector({json.dumps(selector)}), s = getComputedStyle(el);
      return {{ pressing: el.hasAttribute('data-pressing'), scale: s.scale, filter: s.filter,
               outline: s.outlineStyle }}; }})()""")


# ---------------------------------------------------------------- 1. every button shows it was pressed


def test_a_held_button_looks_pressed_and_lets_go_after_release(page, base_url):
    _projects_page(page, base_url, n=20)
    sel = "hexera-projects tbody tr .pj-runs"
    x, y = _centre(page, sel)
    page._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    page._send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
    page.wait_for(f"!['none', '1'].includes(getComputedStyle(document.querySelector({json.dumps(sel)})).scale)",
                  what="the press to show")
    held = _pressed_look(page, sel)
    _shot(page, "1_button_pressed")
    page._send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
    page.wait_for(f"getComputedStyle(document.querySelector({json.dumps(sel)})).outlineStyle !== 'solid' && "
                  f"['none', '1'].includes(getComputedStyle(document.querySelector({json.dumps(sel)})).scale)",
                  what="the press to go")
    after = _pressed_look(page, sel)
    # press.css: a small press-in, a lighter tint and the accent ring while held, all gone once let go
    assert held["pressing"], held
    assert held["scale"] not in ("none", "1"), held
    assert "brightness" in held["filter"], held
    assert held["outline"] == "solid", held
    assert not after["pressing"] and after["scale"] in ("none", "1") and after["outline"] != "solid", after


def test_the_press_style_reaches_every_kind_of_control_in_the_workspace(page, base_url):
    _demo(page, base_url)
    got = page.evaluate("""(async () => {
      const kinds = ['#workbench > .ws-top .ws-cr-part', '#input-inner button:not(:disabled)',
                     '.v-bar button:not(:disabled)', '#workbench a[href], #workbench [role=tab]'];
      const out = [];
      for (const sel of kinds) {
        const el = document.querySelector(sel);
        if (!el) { out.push([sel, 'missing']); continue; }
        el.setAttribute('data-pressing', '');
        const s = getComputedStyle(el);                 // (the press-in runs with the frames, not with a clock)
        for (let i = 0; i < 100 && ['none', '1'].includes(s.scale); i++) await new Promise((r) => setTimeout(r, 50));
        out.push([sel, [s.scale, s.outlineStyle]]);
        el.removeAttribute('data-pressing');
      }
      return out;
    })()""")
    for sel, look in got:
        assert look != "missing", f"no control found for {sel}"
        assert look[0] not in ("none", "1") and look[1] == "solid", f"{sel} shows no press: {look}"


def test_a_slow_action_shows_it_is_working_and_cannot_be_pressed_twice(page, base_url):
    _mock(page, base_url)
    got = page.evaluate("""(async () => {
      const { busy } = await import('/static/js/core/press.js');
      const b = document.createElement('button'); b.textContent = 'Save'; document.body.append(b);
      let calls = 0, release;
      const gate = new Promise((r) => { release = r; });
      const first = busy(b, () => { calls++; return gate; });
      const during = { busy: b.getAttribute('aria-busy'), disabled: b.disabled, spin: !!b.querySelector('.press-spin') };
      busy(b, () => { calls++; });
      release('done');
      const result = await first;
      const after = { busy: b.getAttribute('aria-busy'), disabled: b.disabled, spin: !!b.querySelector('.press-spin'),
                      text: b.textContent };
      b.remove();
      return { during, after, calls, result };
    })()""")
    assert got["during"] == {"busy": "true", "disabled": True, "spin": True}, got
    assert got["after"] == {"busy": None, "disabled": False, "spin": False, "text": "Save"}, got
    assert got["calls"] == 1 and got["result"] == "done", got


# ---------------------------------------------------------------- 2. the part's dropdown in the top bar


def test_the_part_dropdown_opens_over_the_chat_and_rename_is_kept(page, base_url):
    _demo(page, base_url)
    x, y = _centre(page, "#workbench > .ws-top .ws-cr-part")
    page.click(x, y)
    page.wait_for("document.querySelector('.ws-cr-menu').matches(':popover-open')", what="the part's menu to open")
    opened = page.evaluate("""(() => {
      const m = document.querySelector('.ws-cr-menu'), r = m.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + r.width / 2, r.top + 12);
      return { expanded: document.querySelector('.ws-cr-part').getAttribute('aria-expanded'),
               items: [...m.querySelectorAll('[role=menuitem]')].map((b) => b.textContent),
               onTop: !!hit && m.contains(hit) };
    })()""")
    _shot(page, "2_dropdown_open")
    assert opened["expanded"] == "true", opened
    assert opened["items"] == ["Rename", "CAD revisions", "New part"], opened
    assert opened["onTop"], "the menu is drawn under something else"

    page.evaluate("document.querySelector('.ws-cr-menu [data-a=rename]').click()")
    page.wait_for("!!document.querySelector('.ws-cr-input')", what="the name box")
    page.evaluate("""(() => { const b = document.querySelector('.ws-cr-input'); b.value = 'Left wing, rev B';
      b.dispatchEvent(new Event('input')); })()""")
    page.press("Enter", code="Enter", vk=13)
    page.wait_for("document.querySelector('.ws-cr-part').textContent === 'Left wing, rev B' && "
                  "!document.querySelector('.ws-cr-input')", what="the new name in the top bar")
    # kept by the server (the mock's store), so the Projects list and sidebar read it too
    kept = page.evaluate("""(async () => {
      const list = await (await fetch('/api/v1/projects')).json();
      return list.items.map((p) => p.title);
    })()""")
    assert "Left wing, rev B" in kept, kept


def test_escape_keeps_the_old_name(page, base_url):
    _demo(page, base_url)
    before = page.evaluate("document.querySelector('.ws-cr-part').textContent")
    page.evaluate("document.querySelector('.ws-cr-part').click()")
    page.evaluate("document.querySelector('.ws-cr-menu [data-a=rename]').click()")
    page.wait_for("!!document.querySelector('.ws-cr-input')", what="the name box")
    page.evaluate("document.querySelector('.ws-cr-input').value = 'Something else'")
    page.press("Escape", code="Escape", vk=27)
    page.wait_for("!document.querySelector('.ws-cr-input')", what="the box to close")
    assert page.evaluate("document.querySelector('.ws-cr-part').textContent") == before


# ---------------------------------------------------------------- 3. search on the Projects page


def test_search_finds_every_project_as_you_type_the_ones_not_loaded_too(page, base_url):
    _projects_page(page, base_url, n=300)
    got = page.evaluate("""(async () => {
      const box = document.querySelector('.pj-search'), out = {};
      const rows = () => [...document.querySelectorAll('hexera-projects tbody tr')];
      const line = () => document.querySelector('.pj-more');
      for (const q of ['manifold', 'door 29', 'mirror_287.step', 'shell 286', 'zzz', '']) {
        box.value = q; box.dispatchEvent(new Event('input'));
        const o = out[q] = { at_once: rows().length };
        for (let i = 0; i < 200 && !line().hidden; i++) await new Promise((r) => setTimeout(r, 20));
        o.titles = rows().map((t) => t.querySelector('.row-link').textContent);
        o.none = document.querySelector('.pj-none').hidden ? '' : document.querySelector('.pj-none').textContent;
        o.asked = ASKED.filter((a) => a.q === q).length;
      }
      return out;
    })()""", timeout=60)
    # the loaded rows that match stand with the keystroke, before any answer; what is not loaded follows
    assert 0 < got["manifold"]["at_once"] < len(got["manifold"]["titles"]) + 1, got["manifold"]
    assert all("Manifold" in t for t in got["manifold"]["titles"]), got["manifold"]
    assert got["door 29"]["titles"] == ["Door panel 290", "Door panel 294", "Door panel 298"], got["door 29"]
    assert got["mirror_287.step"]["titles"] == ["Mirror 287"], got["mirror_287.step"]     # the part's file finds it too
    assert got["shell 286"]["titles"] == ["Door panel 286"], got["shell 286"]             # and its kind of mesh
    assert got["zzz"]["titles"] == [] and got["zzz"]["none"] == "No project matches “zzz”.", got["zzz"]
    assert len(got[""]["titles"]) >= 8 and got[""]["asked"] == 0, got[""]
    # a keystroke costs what drawing the rows costs and little more: the two by turns, for this machine has other work too
    key, draw = page.evaluate("""(() => {
      const el = document.querySelector('hexera-projects'), box = el.querySelector('.pj-search'), key = [], draw = [];
      const timed = (into, what) => { const t = performance.now(); what(); into.push(performance.now() - t); };
      box.value = 'a';
      for (let i = 0; i < 31; i++) {
        timed(draw, () => el.paint());
        timed(key, () => box.dispatchEvent(new Event('input')));
      }
      return [key, draw].map((all) => all.sort((a, b) => a - b)[15]);
    })()""")
    assert key < 5 * draw, f"a keystroke took {key:.2f} ms, drawing the rows {draw:.2f} ms"
    page.evaluate("(() => { const b = document.querySelector('.pj-search'); b.value = 'manifold'; "
                  "b.dispatchEvent(new Event('input')); })()")
    _shot(page, "3_search")


def test_a_search_says_when_it_got_no_answer_and_only_the_last_words_typed_count(page, base_url):
    _projects_page(page, base_url, n=300, first="""globalThis.LATE = [];
      globalThis.__WS_PROJECTS_ANSWER__ = (u, o, a) => {
        const q = u.searchParams.get("q");
        if (q === "gone") return Promise.resolve(new Response("{}", { status: 403 }));
        if (q === "manifold") return new Promise((r) => LATE.push(() => r(new Response(JSON.stringify(a)))));
        return null; };""")
    typed = ("(() => { const b = document.querySelector('.pj-search'); b.value = %s; "
             "b.dispatchEvent(new Event('input')); })()")
    page.evaluate(typed % "'manifold'")
    page.wait_for("LATE.length > 0", what="the first search")
    page.evaluate(typed % "'mirror 287'")
    page.wait_for("document.querySelectorAll('hexera-projects tbody tr').length === 1", what="the second search")
    page.evaluate("LATE.forEach((go) => go())")
    page.settle(0.2)
    assert page.evaluate("document.querySelector('hexera-projects tbody .row-link').textContent") == "Mirror 287"
    page.evaluate(typed % "'gone'")
    page.wait_for("/couldn't search all your projects/.test(document.querySelector('.pj-more').textContent)",
                  what="the search that got no answer")
    assert page.evaluate("document.querySelector('.pj-none').hidden"), "nothing found is said only when it was searched"


# ---------------------------------------------------------------- 3b. the list is there at once and never hangs


def test_the_page_asks_for_what_its_window_shows_and_the_next_rows_on_the_way_down(page, base_url):
    _projects_page(page, base_url, n=300)
    page.settle(0.5)
    first = page.evaluate("""(() => {
      const rows = [...document.querySelectorAll('hexera-projects tbody tr')], h = rows[0].offsetHeight;
      return { n: rows.length, asked: ASKED.map((a) => [a.limit, a.before]), h,
               fits: Math.ceil((innerHeight - rows[0].getBoundingClientRect().top) / h),
               scrolls: document.scrollingElement.scrollHeight > innerHeight || [...document.querySelectorAll('.main, .page')]
                 .some((e) => e.scrollHeight > e.clientHeight + 1) };
    })()""")
    assert first["asked"] == [[first["fits"] + 2, None]], f"one question for both lists, a windowful and two rows: {first}"
    assert first["n"] == first["fits"] + 2 and first["scrolls"], first
    page.evaluate("document.querySelector('hexera-projects tbody tr:last-child').scrollIntoView()")
    page.wait_for(f"document.querySelectorAll('hexera-projects tbody tr').length > {first['n']}", what="the next rows")
    page.settle(0.4)
    ids = page.evaluate("[...document.querySelectorAll('hexera-projects tbody tr')].map((t) => t.dataset.id)")
    assert len(ids) == len(set(ids)) and ids[first["n"]:] == [f"p-{i}" for i in range(first["n"] - 1, len(ids) - 1)], ids
    more = page.evaluate("ASKED.slice(1).map((a) => [a.limit, a.before])")
    assert more and all(limit == first["n"] and before for limit, before in more), more
    # a list read anew keeps the older rows that were loaded
    page.evaluate("(async () => { const d = await import('/static/js/projects/data.js'); await d.read(); })()")
    assert page.evaluate("[...document.querySelectorAll('hexera-projects tbody tr')].map((t) => t.dataset.id)") == ids
    _shot(page, "3b_scrolled")


def test_a_taller_window_asks_for_the_rows_it_lacks(page, base_url):
    _projects_page(page, base_url, n=300)
    page.settle(0.3)
    was = page.evaluate("document.querySelectorAll('hexera-projects tbody tr').length")
    page.evaluate("""(() => { Object.defineProperty(globalThis, 'innerHeight', { value: innerHeight * 3, configurable: true });
      dispatchEvent(new Event('resize')); })()""")
    page.wait_for(f"document.querySelectorAll('hexera-projects tbody tr').length > {was}", what="the rows of a taller window")


def test_a_connection_that_never_answers_is_given_up_and_asked_again(page, base_url):
    """The first question hangs for ever (a laptop that slept, a dropped network): the page leaves it and asks again."""
    rows = _projects_page(page, base_url, n=20, first=_FAST % 20 + """
      let n = 0; globalThis.__WS_PROJECTS_ANSWER__ = () => (n++ ? null : new Promise(() => {}));
      globalThis.SAID = new Set();
      const look = setInterval(() => { const s = document.querySelector('.pj-state'); if (s) SAID.add(s.textContent); }, 5);""")
    assert rows > 1
    said = page.evaluate("[...SAID]")
    assert any("No answer yet. We are asking again." in s for s in said), said
    assert page.evaluate("ASKED.length") >= 2


def test_no_answer_at_all_ends_in_the_notice_with_its_button(page, base_url):
    _projects_page(page, base_url, n=20, first=_FAST % 60 + """
      globalThis.DEAD = true; globalThis.__WS_PROJECTS_ANSWER__ = () => (DEAD ? new Promise(() => {}) : null);""",
                   until="el.querySelector('.pj-state').dataset.state === 'failed'")
    got = page.evaluate("""({ list: document.querySelector('.pj-state').textContent,
      side: document.querySelector('hexera-recent').textContent, tries: ASKED.length })""")
    assert "We couldn't load your projects" in got["list"] and "Try again" in got["list"], got
    assert "Couldn't load your projects." in got["side"] and "Try again" in got["side"], got
    assert "Loading" not in got["list"] + got["side"], got
    assert got["tries"] >= 3, got
    _shot(page, "3b_no_answer")
    page.evaluate("DEAD = false; document.querySelector('.pj-retry').click()")
    page.wait_for("document.querySelectorAll('hexera-projects tbody tr').length > 1", what="the list after Try again")
    page.wait_for("document.querySelectorAll('hexera-recent .sidebar__run').length > 0", what="the sidebar after Try again")
    assert page.evaluate("document.querySelector('.pj-state').textContent") == ""


def test_the_page_seen_again_or_a_network_that_is_back_asks_at_once(page, base_url):
    """At the page's own pace: the hanging question is left the moment the page is seen, not when its time is up."""
    for event in ("document.dispatchEvent(new Event('visibilitychange'))", "dispatchEvent(new Event('online'))"):
        _projects_page(page, base_url, n=20, first="""
          let n = 0; globalThis.__WS_PROJECTS_ANSWER__ = () => (n++ ? null : new Promise(() => {}));""",
                       until="ASKED.length === 1")
        assert page.evaluate("document.querySelectorAll('hexera-projects tbody tr').length") == 0
        took = page.evaluate(f"""(async () => {{ const t = performance.now(); {event};
          for (let i = 0; i < 400 && !document.querySelector('hexera-projects tbody tr'); i++) await new Promise((r) => setTimeout(r, 5));
          return performance.now() - t; }})()""")
        assert page.evaluate("document.querySelectorAll('hexera-projects tbody tr').length") > 1, event
        limit = page.evaluate("(async () => (await import('/static/js/projects/data.js')).TRY_MS)()")
        assert took < limit / 2, f"{event}: the list came after {took:.0f} ms"


def test_a_row_that_cannot_be_drawn_is_told_and_costs_no_other_row(page, base_url):
    _projects_page(page, base_url, n=20, first="""globalThis.__WS_PROJECTS__.splice(2, 0, null);
      globalThis.__WS_PROJECTS__[4].runs = null;""")
    page.settle(0.3)
    got = page.evaluate("""({ state: document.querySelector('.pj-state').textContent,
      rows: [...document.querySelectorAll('hexera-projects tbody tr')].map((t) => t.textContent).slice(0, 5),
      side: [...document.querySelectorAll('hexera-recent .sidebar__run-title')].map((t) => t.textContent) })""")
    assert got["state"] == "", got
    assert got["rows"][3] == "This project can't be shown." and "Manifold 1" in got["rows"][2], got
    assert "Loading" not in str(got["side"]) and len(got["side"]) == 6, got
    _shot(page, "3b_a_row_lost")


def test_a_list_that_cannot_be_drawn_is_shown_as_failed_never_as_loading(page, base_url):
    _projects_page(page, base_url, n=20, first="""customElements.whenDefined('hexera-projects').then((C) => {
        C.prototype.measure = () => 20; C.prototype.paint = () => { throw new Error('a page test'); }; });
      customElements.whenDefined('hexera-recent').then((C) => { C.prototype.draw = () => { throw new Error('a page test'); }; });""",
                   until="el.querySelector('.pj-state').dataset.state === 'failed'")
    got = page.evaluate("""({ list: document.querySelector('.pj-state').textContent,
      side: document.querySelector('hexera-recent').textContent })""")
    assert "We couldn't load your projects" in got["list"] and "Try again" in got["list"], got
    assert "Couldn't show your projects." in got["side"], got


def test_an_unchanged_list_is_asked_for_by_its_etag_and_not_drawn_again(page, base_url):
    _projects_page(page, base_url, n=20, first="""globalThis.__WS_PROJECTS_ANSWER__ = (u, o, a) => {
        const tag = 'W/"' + JSON.stringify(a.items.map((p) => [p.id, p.title])).length + '-' + (globalThis.TURN || 0) + '"';
        return Promise.resolve((o.headers || {})["If-None-Match"] === tag ? new Response(null, { status: 304 })
          : new Response(JSON.stringify(a), { headers: { ETag: tag } })); };""")
    page.settle(0.3)
    got = page.evaluate("""(async () => {
      const d = await import('/static/js/projects/data.js');
      const row = () => document.querySelector('hexera-projects tbody tr'), was = row();
      was.querySelector('.col-when').textContent = 'old';
      await d.read();
      const kept = { same: row() === was, when: was.querySelector('.col-when').textContent, etag: ASKED.at(-1).etag };
      globalThis.TURN = 1;
      await d.read();
      return { kept, anew: row() !== was };
    })()""")
    assert got["kept"]["etag"], got
    assert got["kept"]["same"] and got["kept"]["when"] != "old", f"the rows stand, their ages are the present ones: {got}"
    assert got["anew"], got


def test_an_api_from_before_the_paging_still_gives_its_newest_rows(page, base_url):
    """During a release the page can be newer than the API, which knows no `next`, `before` or `q`."""
    _projects_page(page, base_url, n=300, first="""globalThis.__WS_PROJECTS_ANSWER__ = (u, o, a) => {
        const n = Number(u.searchParams.get("limit"));
        return Promise.resolve(new Response(JSON.stringify({ items: __WS_PROJECTS__.slice(0, n), more: true }))); };""")
    page.evaluate("document.querySelector('hexera-projects tbody tr:last-child').scrollIntoView()")
    page.settle(0.5)
    got = page.evaluate("""({ n: document.querySelectorAll('hexera-projects tbody tr').length, asked: ASKED.length,
      line: document.querySelector('.pj-more').textContent })""")
    assert got["asked"] == 1 and got["line"] == f"Showing your {got['n']} newest projects.", got


# ---------------------------------------------------------------- 4. one row per project, its runs in a dropdown


def test_one_row_per_project_and_its_runs_in_a_dropdown(page, base_url):
    _projects_page(page, base_url, n=6)
    api = page.evaluate("(async () => (await (await fetch('/api/v1/projects')).json()).items)()")
    demo = api[0]
    assert demo["run_count"] > 1, "the demo part should have several builds"
    got = page.evaluate("""(() => [...document.querySelectorAll('hexera-projects tbody tr')].map((t) => ({
      id: t.dataset.id, title: t.querySelector('.row-link').textContent, href: t.querySelector('.row-link').getAttribute('href'),
      runs: (t.querySelector('.pj-runs') || {}).textContent || '' })))()""")
    # every build of the demo part sits in its one row, not a row each
    assert [r["id"] for r in got] == [p["id"] for p in api], got
    assert got[0]["title"] == demo["title"] and got[0]["runs"].strip() == str(demo["run_count"]), got[0]
    assert got[0]["href"] == f"/runs/{demo['latest_run_id']}", got[0]

    x, y = _centre(page, "hexera-projects tbody tr .pj-runs")
    page.click(x, y)
    page.wait_for("!!document.querySelector('.pj-menu') && document.querySelector('.pj-menu').matches(':popover-open')",
                  what="the runs menu")
    menu = page.evaluate("""(() => { const m = document.querySelector('.pj-menu');
      return { head: m.querySelector('.pj-menu-head, [class*=head]')?.textContent || '',
               runs: [...m.querySelectorAll('a.pj-menu-run')].map((a) => [a.getAttribute('href'), a.textContent]) }; })()""")
    _shot(page, "4_projects_runs_dropdown")
    assert demo["title"] in menu["head"], menu["head"]
    assert [h for h, _ in menu["runs"]] == [f"/runs/{r['id']}" for r in demo["runs"]], menu["runs"]
    # the run's build as the picker names it (the server's build_name), never the ledger "#n"
    named = [(r["build_name"], said) for r, (_h, said) in zip(demo["runs"], menu["runs"], strict=True)
             if r.get("build_name")]
    assert named and all(said.startswith(name) for name, said in named), menu["runs"]
    assert not any("#" in said for _h, said in menu["runs"]), menu["runs"]


def test_the_sidebar_lists_projects_and_hears_a_rename(page, base_url):
    _projects_page(page, base_url, n=12)
    side = page.evaluate("[...document.querySelectorAll('hexera-recent .sidebar__run-title')].map((s) => s.textContent)")
    rows = page.evaluate("[...document.querySelectorAll('hexera-projects tbody .row-link')].map((a) => a.textContent)")
    assert side == rows[:8], (side, rows[:8])
    sid = page.evaluate("document.querySelector('hexera-projects tbody tr').dataset.id")
    page.evaluate(f"(async () => {{ const d = await import('/static/js/projects/data.js'); "
                  f"await d.rename({json.dumps(sid)}, 'Renamed part'); }})()")
    page.wait_for("document.querySelector('hexera-recent .sidebar__run-title').textContent === 'Renamed part' && "
                  "document.querySelector('hexera-projects tbody .row-link').textContent === 'Renamed part'",
                  what="the rename in the sidebar and the list")


# ---------------------------------------------------------------- 5. a user reads "Projects"


def test_the_list_speaks_of_projects(page, base_url):
    _projects_page(page, base_url, n=3)
    words = page.evaluate("""(() => {
      const el = document.querySelector('hexera-projects'), out = {};
      for (const k of ['loading', 'waiting', 'failed', 'empty']) { el.state(k); out[k] = el.querySelector('.pj-state').textContent; }
      el.state('');
      out.head = [...el.querySelectorAll('thead th')].map((t) => t.textContent).join(' ');
      out.search = el.querySelector('.pj-search').placeholder;
      return out;
    })()""")
    assert "Loading your projects" in words["loading"], words
    assert "We couldn't load your projects" in words["failed"] and "Try again" in words["failed"], words
    assert "No projects yet" in words["empty"] and "Start a project" in words["empty"], words
    assert words["head"].split()[0] == "Project", words
    assert words["search"] == "Search by part or project name", words
    for text in words.values():
        assert not re.search(r"\byour runs\b|\bNo runs\b|\bRuns page\b", text), text


def test_the_console_names_the_page_projects():
    src = REPO / "apps" / "console" / "src" / "app"
    sidebar = (src / "_components" / "sidebar.tsx").read_text(encoding="utf-8")
    runs_page = (src / "(dashboard)" / "runs" / "page.tsx").read_text(encoding="utf-8")
    sections = (src / "_components" / "sections.ts").read_text(encoding="utf-8")
    assert ">Projects<" in runs_page and "<ProjectsList" in runs_page
    assert "New project" in sidebar and "<RecentProjects" in sidebar
    assert '"Projects"' in sections
    for text in (sidebar, runs_page, sections):
        assert not re.search(r">\s*Runs\s*<|\"Runs\"|>\s*New run\s*<|We couldn't load your runs", text)


def test_the_sidebars_list_takes_its_number_the_way_react_hands_it_over(page, base_url):
    """React sets a value as a PROPERTY where the element has one of that name (24 Dec: `limit` was a method of the
    element; the number took its place, and neither list ever read)."""
    _projects_page(page, base_url, n=20)
    page.evaluate("""(() => { const el = document.createElement("hexera-recent"); el.id = "handed"; el.limit = 3;
      el.setAttribute("runs-href", "/runs"); document.body.append(el); })()""")
    page.wait_for("document.querySelectorAll('#handed .sidebar__run').length > 0", what="its rows")
    assert page.evaluate("document.querySelectorAll('#handed .sidebar__run').length") == 3
    assert not page.page_errors, page.page_errors
