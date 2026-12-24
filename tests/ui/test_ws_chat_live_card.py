# Responsibility: Verify THE ONE SLOT right above the chat box in the shipped page on ?mock=1, and in it THE CARD AS A
#   STRUCTURED FORM (brief item 5, mockups v2 b_card_*, approved 21 Dec): the real rows of the card's form (settings,
#   limits, outputs, a family's variables), the editable ones editable; SAVE, THEN PROCEED - an unchanged card has a
#   quiet Save and Proceed as the server allows; an edit lights Save, holds Proceed and adds nothing to the chat (no
#   message, no bubble, no request); putting the old value back dims Save; Save posts the ops against the revision on
#   screen and Proceed then builds exactly the saved revision; a value that can't work is said on its own row in the
#   server's words and Proceed stays held; a family card shows its range and says to ask Opus in the chat. Also the
#   slot's other states (nothing while the part is read, a failed reading), a closed Proceed's reason beside it for
#   every reason there is, the repair choice,
#   a refused press, the record in the conversation after Proceed, a reload, and a narrow chat. Pictures of each state
#   into SHOTS_DIR (1440x900, and 1920x1080 for the clean card) when CARD_SHOTS is set.
# Boundaries: cards come the way the composer sends them (composer.noteCard / registry.emitPush "live_card"); Save and
#   Proceed go through the composer's own saveCardEdits / pressCard, with only the /chat/card requests stood in for.
#   The stand-in answers a Save with application/card_form.edit_form itself (the server's own checks and words), in
#   the shapes of contracts/workspace.LiveCard and api/v1/chat_card.py.
from __future__ import annotations

import copy
import json
import os

import pytest
from _shots import screenshot, set_viewport
from conftest import REPO, assert_clean
from test_ws_chat_flow import _open

from meshpipeline.application import card_form as CF
from meshpipeline.application import card_part as CARD
from meshpipeline.application import card_press as CP
from meshpipeline.application.card_press import OLD_CARD, SAVE_ROWS

pytestmark = pytest.mark.ui

FIX = REPO / "tests" / "fixtures" / "workspace"
FORM = json.loads((FIX / "live_card_form.json").read_text(encoding="utf-8"))
FAMILY_FORM = json.loads((FIX / "live_card_family.json").read_text(encoding="utf-8"))
SHOTS = os.environ.get("CARD_SHOTS")


def _card(kind="family", title="Mesh family", rev=1, rows=None, **more):
    return {"id": "c_1", "revision": rev, "kind": kind, "ref": None if kind == "plan" else "r_7", "title": title,
            "rows": rows if rows is not None else [["Meshes", "3"], ["Elements", "about 150k / 300k / 600k"],
                                                   ["Element", "Tetrahedra"], ["Engine", "Tetrahedral mesher"]],
            "state": "waiting", "can_approve": True, "missing": "", "button": "Proceed", "started": None, **more}


FAMILY = _card()
PLAN = _card("plan", "Single mesh", rows=[["Element", "Tetrahedra"], ["Size", "4 mm"]],
             repair={"choice": "direct", "suggested": False, "why": "", "locked": False})


def saved_card(card, ops):
    """The card as the server writes it after a Save of `ops` (application/card_form.edit_form): its next revision."""
    form, _said, _ops = CF.edit_form(copy.deepcopy(card["form"]), ops, kind=card["kind"])
    rev = card["revision"] + 1
    return {**card, "revision": rev, "form": {**form, "revision": rev}}


def refused_rows(card, ops):
    """The rows the server says can't work for `ops` (application/card_form.RowErrors), as 422 carries them."""
    with pytest.raises(CF.RowErrors) as ei:
        CF.edit_form(copy.deepcopy(card["form"]), ops, kind=card["kind"])
    return ei.value.rows


#: the slot as a person sees it, and what the conversation holds
READ = """(() => {
  const el = document.getElementById('live-card'), inner = document.getElementById('input-inner');
  const box = inner.getBoundingClientRect();
  const vis = (e) => !!e && e.checkVisibility() && e.getBoundingClientRect().height > 0;
  const words = (e) => e ? e.textContent.replace(/\\s+/g, ' ').trim() : '';
  const cc = [...document.querySelectorAll('#cc > *')].filter(vis);
  const out = { slots: document.querySelectorAll('.lc:not(.lc-record)').length, boxTop: Math.round(box.top),
    chat: cc.map((e) => e.classList.contains('lc-record') ? 'record' : e.classList.contains('user') ? 'user' : 'other'),
    ccHtml: document.getElementById('cc').innerHTML.length };
  if (!vis(el)) return { ...out, shown: false };
  const go = el.querySelector('.lc-go'), save = el.querySelector('.lc-save'), r = el.getBoundingClientRect();
  const g = go && go.getBoundingClientRect(), s = save && save.getBoundingClientRect();
  return { ...out, shown: true, mode: el.dataset.mode, host: el.parentElement.id, first: el.parentElement.firstElementChild === el,
    above: r.bottom <= box.top + 1, height: Math.round(r.height), width: Math.round(r.width), boxWidth: Math.round(box.width),
    inside: document.documentElement.scrollWidth <= innerWidth,
    say: words(el.querySelector('.lc-say')), title: words(el.querySelector('.lc-title')), sub: words(el.querySelector('.lc-sub')),
    state: el.dataset.state || null, dirty: Number(el.dataset.dirty || 0),
    word: words(el.querySelector('.lc-state')), foot: words(el.querySelector('.lc-says')),
    go: vis(go) ? go.textContent : null, off: !!(go && go.disabled), save: vis(save) ? !save.disabled : null,
    saveBeside: !!(g && s && Math.abs(s.top - g.top) <= 2 && s.right <= g.left), goAtRight: g ? Math.round(r.right - g.right) <= 20 : null,
    sections: [...el.querySelectorAll('.lc-sh')].map(words),
    goal: words(el.querySelector('.lc-gt')),
    rows: [...el.querySelectorAll('.lc-body .lc-r[data-row]')].map((x) => x.dataset.row),
    changed: [...el.querySelectorAll('.lc-body [data-row].lc-changed')].map((x) => x.dataset.row),
    was: [...el.querySelectorAll('.lc-body .lc-was')].map(words).filter(Boolean),
    bad: [...el.querySelectorAll('.lc-body .lc-r.lc-bad')].map((x) => x.dataset.row),
    why: [...el.querySelectorAll('.lc-why')].map(words),
    fields: el.querySelectorAll('.lc-body input:not([type=checkbox]), .lc-body select').length,
    files: [...el.querySelectorAll('.lc-file')].map((x) => { const i = x.querySelector('input'); return [words(x.querySelector('span')), i ? i.checked : true, !!i && !i.disabled]; }),
    note: words(el.querySelector('.lc-note')), details: [...el.querySelectorAll('.lc-row')].map((x) => [...x.children].map(words)) };
})()"""


def _push(page, card, reading="__none__"):
    msg = {"status": "live_card", "card": card}
    if reading != "__none__":
        msg["part_reading"] = reading
    page.evaluate(f"""(async () => {{ (await import('/static/js/workspace/registry.js')).emitPush({json.dumps(msg)});
      await new Promise((r) => setTimeout(r, 250)); }})()""")
    return page.evaluate(READ)


def _turn(page, state):
    page.evaluate(f"""(async () => {{ (await import('/static/js/workspace/registry.js')).setTurnState('{state}');
      await new Promise((r) => setTimeout(r, 60)); }})()""")
    return page.evaluate(READ)


def _click(page, sel):
    page.evaluate(f"document.querySelector({json.dumps(sel)}).click()")
    page.settle(0.1)
    return page.evaluate(READ)


def _type(page, row, text):
    """Typed into a row's value as a person does: the field in focus, its text selected, the keys sent."""
    page.evaluate(f"""(() => {{ const i = document.querySelector('#live-card [data-edit="{row}"]'); i.focus(); i.select(); }})()""")
    page._send("Input.insertText", {"text": text})
    page.settle(0.05)
    return page.evaluate(READ)


def _pick(page, sel, label):
    page.evaluate(f"""(() => {{ const s = document.querySelector({json.dumps(sel)});
      s.value = [...s.options].find((o) => o.textContent === {json.dumps(label)}).value;
      s.dispatchEvent(new Event('change', {{ bubbles: true }})); }})()""")
    page.settle(0.05)
    return page.evaluate(READ)


def _shot(page, name, width=1440, height=900):
    if not SHOTS:
        return
    set_viewport(page, width, height)
    page.settle(0.3)
    screenshot(page, f"{name}_{width}.png")


@pytest.fixture
def chat(page, base_url):
    set_viewport(page, 1440, 900)
    _open(page, base_url)
    page.settle(0.4)                     # (the reopened part's own card read has come back by now)
    page.evaluate("import('/static/js/shell/composer.js').then((c) => c.noteCard(null))")
    _push(page, None, None)
    _turn(page, "idle")
    return page


#: the /chat/card requests stood in for, as api/v1/chat_card.py answers them: window.__answer(kind, body) ->
#: [status, body], kind "read" | "approve" | "repair" | "save" | "change" | "working"; every card request kept in window.__sent as [kind, body],
#: every POST's url in window.__posts
SERVER = """(async () => {
  (await import('/static/js/core/state.js')).set.sessionId('mock-wing');
  window.__sent = []; window.__posts = [];
  if (!window.__realFetch) window.__realFetch = window.fetch;
  window.fetch = async (u, o) => {
    const url = String(u && u.url || u);
    if ((o && o.method) === 'POST') window.__posts.push(url);
    const m = /\\/chat\\/card\\/[^/]+(\\/approve|\\/repair|\\/save|\\/change|\\/working)?$/.exec(url);
    if (!m) return window.__realFetch(u, o);
    const kind = m[1] ? m[1].slice(1) : 'read', body = o && o.body ? JSON.parse(o.body) : null;
    window.__sent.push([kind, body]);
    await new Promise((r) => setTimeout(r, window.__ms || 120));
    const [status, out] = window.__answer(kind, body);
    return new Response(JSON.stringify(out), { status, headers: { 'Content-Type': 'application/json' } });
  };
  window.__C = await import('/static/js/shell/composer.js');
})()"""


def _server(page, answer, card=None):
    page.evaluate(SERVER)
    page.evaluate(f"window.__answer = {answer}")
    if card is not None:
        page.evaluate(f"window.__C.noteCard({json.dumps(card)})")
        page.settle(0.15)


def _sent(page):
    """What went to the card, but its reads and the word that the user is at work on it (their machine kept: RUN-20)."""
    return page.evaluate("window.__sent.filter((s) => s[0] !== 'read' && s[0] !== 'working')")


# ------------------------------------------------------------------------------------------------ the form
def test_an_unchanged_card_shows_its_real_rows_with_a_quiet_save_and_proceed_as_the_server_allows(chat):
    _server(chat, "(kind) => [500, {}]", FORM)
    got = chat.evaluate(READ)
    f = FORM["form"]
    assert got["shown"] and got["mode"] == "card" and got["host"] == "input-bar" and got["first"] and got["above"], got
    assert got["title"] == FORM["title"] and got["sub"] == "· for FEA" and got["goal"] == f["goal"]["text"], got
    assert got["sections"] == ["Settings", "Limits", "Outputs"], got
    # every row is the form's own, in its order (the repair choice first: a choice the card can make)
    assert got["rows"] == ["repair", *[s["id"] for s in f["settings"]], *[lim["id"] for lim in f["limits"]]], got
    assert got["files"] == [[o["label"], o["ticked"], o["editable"]] for o in f["outputs"]], got
    # quiet: nothing differs from the saved card, so Save is off; Proceed is on, as the server allows it
    assert got["save"] is False and got["go"] == "Proceed" and not got["off"] and got["state"] == "ready", got
    assert got["word"] == "Waits for Proceed" and got["foot"] == "Only Proceed starts the mesh." and got["dirty"] == 0, got
    assert got["saveBeside"] and got["goAtRight"] and got["changed"] == [] and got["why"] == [], got
    assert got["inside"], "nothing runs off the page"
    _shot(chat, "card_clean")
    _shot(chat, "card_clean", 1920, 1080)
    set_viewport(chat, 1440, 900)
    # the server says it can't be pressed yet (the part is still read): Proceed waits, Save still quiet
    held = _push(chat, {**FORM, "revision": 5, "can_approve": False, "form": {**f, "revision": 5}},
                 {"state": "running", "why": "", "seconds": 3})
    assert held["off"] and held["save"] is False and held["word"] == "Still reading your part…", held
    assert_clean(chat, "the card as a form")


def test_an_edit_lights_save_holds_proceed_adds_nothing_to_the_chat_and_the_old_value_dims_it_again(chat):
    _server(chat, "(kind) => [500, {}]", FORM)
    before = chat.evaluate(READ)
    got = _type(chat, "size.base", "2.0")
    assert got["save"] is True and got["off"] and got["state"] == "held", "Save lights, Proceed waits"
    assert got["changed"] == ["size.base"] and got["was"] == ["2.5 mm"] and got["word"] == "Changed", got
    assert got["foot"] == "1 change, not saved. Proceed opens after Save.", got
    # an edit is not a message: nothing in the chat, and the card is not written - only that the user is at work, with the rows they
    # have changed, once the typing rests: their mesh machine stays ready (RUN-20) and Opus leaves those rows alone
    assert got["chat"] == before["chat"] and got["ccHtml"] == before["ccHtml"], "the conversation is as it was"
    at_work = "window.__sent.filter((s) => s[0] === 'working').map((s) => s[1].rows.map((r) => [r.key, r.value]))"
    chat.wait_for(f"({at_work}).length === 1", timeout=20, what="the rows in the user's hand to be told")
    assert chat.evaluate(at_work) == [[["size.base", 2]]] and _sent(chat) == [], "nothing of the edit is written"
    _shot(chat, "card_edited")
    # a second edit: a choice
    two = _pick(chat, '#live-card [data-pick="elements.order"]', "Linear")
    assert two["changed"] == ["elements.order", "size.base"] and two["foot"].startswith("2 changes, not saved."), two
    assert two["was"] == ["Quadratic", "2.5 mm"], two
    # the old values back, typed another way: Save goes quiet, Proceed comes back
    _pick(chat, '#live-card [data-pick="elements.order"]', "Quadratic")
    back = _type(chat, "size.base", "2.50")
    assert back["save"] is False and not back["off"] and back["changed"] == [] and back["dirty"] == 0, back
    assert back["word"] == "Waits for Proceed" and _sent(chat) == [], back
    chat.wait_for(f"(({at_work}).at(-1) || [0]).length === 0", timeout=20, what="nothing in the user's hand any more")
    assert {p.rsplit("/", 1)[1] for p in chat.evaluate("window.__posts")} == {"working"}, "no other post"
    # the field keeps what was typed and the caret where it was through every redraw
    assert chat.evaluate("document.activeElement.dataset.edit") == "size.base"
    assert_clean(chat, "an edit on the card")


def test_save_posts_the_edits_on_the_revision_on_screen_and_proceed_builds_that_revision(chat):
    ops = [{"op": "set", "key": "elements.order", "value": 1},
           {"op": "set", "key": "size.base", "value": 2},
           {"op": "remove_local_size", "where": ["F12", "F13"]},
           {"op": "add_limit", "metric": "max_aspect_ratio", "value": 8},
           {"op": "tick_output", "format": "unv", "ticked": True}]
    after = saved_card(FORM, ops)
    approved = {**after, "state": "approved", "can_approve": False, "started": {"job_id": None, "study_id": None}}
    _server(chat, f"""(kind, body) => kind === 'save' ? [200, {{ card: {json.dumps(after)}, part_reading: null }}]
      : kind === 'approve' ? (body.revision === {after['revision']} ? [200, {{ card: {json.dumps(approved)}, reply: '',
          job_id: null, study_id: null, change_of: null }}] : [409, {{ detail: {{ message: 'old', card: {json.dumps(after)} }} }}])
      : [200, {{ card: {json.dumps(after)}, part_reading: null }}]""", FORM)
    before = chat.evaluate(READ)
    _type(chat, "size.base", "2")
    _pick(chat, '#live-card [data-pick="elements.order"]', "Linear")
    _click(chat, '#live-card [data-remove="size.local@F12,F13"]')
    added = _pick(chat, "#live-card [data-add-limit]", "Max aspect ratio")
    assert added["rows"][-1] == "limit:max_aspect_ratio" and chat.evaluate(
        "document.activeElement.dataset.edit") == "limit:max_aspect_ratio", "the new limit's value is in hand"
    _type(chat, "limit:max_aspect_ratio", "8")
    _click(chat, '#live-card [data-tick="output:unv"]')
    dirty = chat.evaluate(READ)
    assert dirty["foot"].startswith("5 changes, not saved.") and dirty["off"] and dirty["save"], dirty
    _click(chat, "#live-card .lc-save")
    chat.wait_for("document.querySelector('#live-card').dataset.dirty === '0' && !window.__sent.some((s) => s[0] === 'approve')"
                  " && window.__sent.some((s) => s[0] === 'save')", what="the Save to be taken")
    chat.settle(0.1)
    assert _sent(chat) == [["save", {"id": FORM["id"], "revision": FORM["revision"], "ops": ops}]], _sent(chat)
    saved = chat.evaluate(READ)
    assert saved["save"] is False and not saved["off"] and saved["changed"] == [], "saved: Save quiet, Proceed on"
    assert "size.local@F12,F13" not in saved["rows"] and "limit:max_aspect_ratio" in saved["rows"], saved
    assert chat.evaluate("window.__C.liveCard().revision") == after["revision"]
    assert saved["chat"] == before["chat"], "a Save adds nothing to the chat"
    # Proceed builds exactly the saved revision
    chat.evaluate("document.querySelector('#live-card .lc-go').click()")
    chat.wait_for("!document.getElementById('live-card')", timeout=8, what="the slot to be empty")
    assert _sent(chat)[-1] == ["approve", {"id": FORM["id"], "revision": after["revision"]}], _sent(chat)
    assert chat.evaluate("window.__posts.filter((u) => !/\\/chat\\/card\\/|chat-ticket/.test(u))") == [], "no chat message"


def test_proceed_waits_for_a_save_on_its_way(chat):
    after = saved_card(FORM, [{"op": "set", "key": "size.base", "value": 3}])
    approved = {**after, "state": "approved", "can_approve": False}
    _server(chat, f"""(kind, body) => kind === 'save' ? [200, {{ card: {json.dumps(after)}, part_reading: null }}]
      : kind === 'approve' ? [200, {{ card: {json.dumps(approved)}, reply: '', job_id: null, study_id: null, change_of: null }}]
      : [200, {{ card: {json.dumps(after)}, part_reading: null }}]""", FORM)
    chat.evaluate("window.__ms = 500")
    _type(chat, "size.base", "3")
    chat.evaluate("""(async () => { document.querySelector('#live-card .lc-save').click();
      await new Promise((r) => setTimeout(r, 30)); window.__C.pressCard({}); })()""")
    chat.wait_for("window.__sent.some((s) => s[0] === 'approve')", timeout=8, what="the press")
    assert [s[0] for s in _sent(chat)] == ["save", "approve"] and _sent(chat)[1][1]["revision"] == after["revision"]


def test_a_value_that_cannot_work_is_said_on_its_row_in_the_servers_words_and_proceed_stays_held(chat):
    ops = [{"op": "add_limit", "metric": "max_aspect_ratio", "value": 0.5}]
    rows = refused_rows(FORM, ops)
    assert rows == [{"op": 0, "id": "limit:max_aspect_ratio", "why": "Max aspect ratio must be at least 1."}]
    _server(chat, f"""(kind) => kind === 'save' ? [422, {{ detail: {{ message: {json.dumps(SAVE_ROWS)}, rows: {json.dumps(rows)},
      card: {json.dumps(FORM)} }} }}] : [200, {{ card: {json.dumps(FORM)}, part_reading: null }}]""", FORM)
    _pick(chat, "#live-card [data-add-limit]", "Max aspect ratio")
    _type(chat, "limit:max_aspect_ratio", "0.5")
    _click(chat, "#live-card .lc-save")
    chat.wait_for("document.querySelector('#live-card .lc-why')", what="the row's words")
    got = chat.evaluate(READ)
    assert _sent(chat) == [["save", {"id": FORM["id"], "revision": FORM["revision"], "ops": ops}]], _sent(chat)
    assert got["bad"] == ["limit:max_aspect_ratio"] and got["why"] == ["Max aspect ratio must be at least 1."], got
    assert got["off"] and got["word"] == "Fix one value" and got["foot"] == "One value can't work. Nothing was saved.", got
    assert got["save"] is True, "the edit is still there to fix and save"
    _shot(chat, "card_invalid")
    # a value the server can't read at all is its words too, never the page's
    rows2 = refused_rows(FORM, [{"op": "set", "key": "size.base", "value": "fine"}])
    chat.evaluate(f"""window.__answer = (kind) => [422, {{ detail: {{ message: {json.dumps(SAVE_ROWS)},
      rows: {json.dumps([{**rows2[0], "op": 0}, {**rows[0], "op": 1}])}, card: {json.dumps(FORM)} }} }}]""")
    _type(chat, "size.base", "fine")
    _click(chat, "#live-card .lc-save")
    chat.wait_for("document.querySelectorAll('#live-card .lc-why').length === 2", what="both rows' words")
    two = chat.evaluate(READ)
    assert two["bad"] == ["size.base", "limit:max_aspect_ratio"] and two["word"] == "Fix 2 values", two
    assert two["why"] == ["Base size needs a number.", "Max aspect ratio must be at least 1."], two
    # a new value on a row takes its words away; the other row keeps them
    fixed = _type(chat, "limit:max_aspect_ratio", "8")
    assert fixed["bad"] == ["size.base"] and fixed["why"] == ["Base size needs a number."] and fixed["off"], fixed


def lines_card():
    """An assembly's card: named faces, two fine zones, how its parts are joined (application/card_details)."""
    facts = {"parts": [{"id": f"P{i}", "name": n} for i, n in enumerate(("Plate", "Bolt", "Clip"), 1)],
             "faces": [{"id": "F1", "parts": ["P1", "P2"]}, {"id": "F2", "parts": ["P2", "P3"]}, {"id": "F3", "parts": ["P1"]}]}
    s = {"engine": "gmsh", "card_plan": "Fine at the grip.", "controls": [
        {"id": "C1", "op": "group", "name": "grip", "faces": ["F1"]}, {"id": "C2", "op": "size", "where": ["all"], "size_mm": 3.0},
        {"id": "C3", "op": "graded_size", "from": ["F1"], "near_mm": 0.5, "far_mm": 3.0, "over_mm": 10.0},
        {"id": "C4", "op": "graded_size", "from": ["F3"], "near_mm": 0.8, "far_mm": 3.0, "over_mm": 6.0}]}
    form = CF.plan_form(s, purpose="fea", facts=facts)
    return {**FORM, "form": {**form, "revision": FORM["revision"]}}


def test_everything_else_a_plan_holds_is_a_closed_line_opened_on_a_click_and_changed_like_any_row(chat):
    card = lines_card()
    page = {**card, "form": CF.page_form(card["form"])}
    ids = {(d["id"], n, r["label"]): r["id"] for d in card["form"]["details"] for n, i in enumerate(d["items"]) for r in i["rows"]}
    first = card["form"]["details"][0]
    ops = [{"op": "set_detail", "id": ids["graded_size", 1, "Reach"], "value": 9},
           {"op": "remove_detail", "id": first["items"][0]["id"]},
           {"op": "set_detail", "id": "joints:P2+P3.how", "value": "contact"}]
    ops = sorted(ops, key=lambda o: [o["id"] == first["items"][0]["id"], o["id"].startswith("graded")], reverse=True)
    after = saved_card(card, copy.deepcopy(ops))
    after = {**after, "form": CF.page_form(after["form"])}
    _server(chat, f"(kind) => [200, {{ card: {json.dumps(after)}, part_reading: null }}]", page)
    said = """[...document.querySelectorAll('#live-card .lc-more')].map((b) => [b.querySelector('.lc-c2').textContent,
      b.querySelector('.lc-says-more').textContent, b.getAttribute('aria-expanded')])"""
    assert chat.evaluate(said) == [["Fine zones", "grip, F3", "false"], ["Named groups", "grip \u00b7 F1", "false"],
                                   ["Joints", "Bonded where parts meet", "false"]]
    closed = chat.evaluate(READ)
    assert not any(i in closed["rows"] for i in ids.values()) and closed["foot"] == "Only Proceed starts the mesh.", "closed: one line each"
    _shot(chat, "card_lines_closed")
    # opened: its rows, each with its place; nothing is changed by opening one
    chat.evaluate("document.querySelector('#live-card [data-more=\"graded_size\"]').focus()")
    _click(chat, '#live-card [data-more="graded_size"]')
    got = chat.evaluate(READ)
    assert [i for i in got["rows"] if i in ids.values()] == [ids["graded_size", n, w] for n in (0, 1)
                                                            for w in ("Size there", "Size away", "Reach")], got
    assert got["dirty"] == 0 and got["save"] is False and not got["off"] and got["inside"], got
    assert chat.evaluate("document.activeElement.dataset.more") == "graded_size", "the line keeps the focus"
    got = _type(chat, json.dumps(ids["graded_size", 1, "Reach"])[1:-1].replace("\\", "\\\\"), "9")
    assert got["changed"] == [ids["graded_size", 1, "Reach"]] and got["was"] == ["6 mm"] and got["off"] and got["save"], got
    # (a line with a change in it stays open)
    _click(chat, '#live-card [data-more="graded_size"]')
    assert ids["graded_size", 1, "Reach"] in chat.evaluate(READ)["rows"]
    _click(chat, "#live-card .lc-in .lc-x")
    # how the parts are joined: one row for every pair, one pair picked to have its own
    _click(chat, '#live-card [data-more="joints"]')
    got = _pick(chat, '#live-card [data-add-one="joints"]', "Bolt + Clip")
    assert chat.evaluate("document.activeElement.dataset.pick") == "joints:P2+P3.how" and got["dirty"] == 2, got
    got = _pick(chat, '#live-card [data-pick="joints:P2+P3.how"]', "Contact")
    assert got["dirty"] == 3 and got["foot"].startswith("3 changes, not saved.") and got["inside"], got
    _shot(chat, "card_lines_open")
    _click(chat, "#live-card .lc-save")
    chat.wait_for("document.querySelector('#live-card').dataset.dirty === '0' && window.__sent.some((s) => s[0] === 'save')",
                  what="the Save to be taken")
    assert _sent(chat) == [["save", {"id": card["id"], "revision": card["revision"], "ops": ops}]], _sent(chat)
    # as the server has it now: one zone, one pair with its own
    lines = {n: w for n, w, _open in chat.evaluate(said)}
    assert "Contact on 1 pair, Bonded elsewhere" in after["form"]["details"][-1]["says"] and set(lines) == {"Fine zones", "Named groups", "Joints"}
    rows = chat.evaluate(READ)["rows"]
    assert "joints:P2+P3.how" in rows and not any("F1" in r and r.startswith("graded") for r in rows), rows
    assert_clean(chat, "the card's closed lines")


def test_a_value_in_a_line_that_cannot_work_is_said_under_its_row_and_a_narrow_chat_holds_it(chat):
    card = lines_card()
    page = {**card, "form": CF.page_form(card["form"])}
    row = next(r for r in card["form"]["details"][0]["items"][0]["rows"] if r["label"] == "Reach")
    rows = refused_rows(card, [{"op": "set_detail", "id": row["id"], "value": -1}])
    _server(chat, f"""(kind) => kind === 'save' ? [422, {{ detail: {{ message: {json.dumps(SAVE_ROWS)}, rows: {json.dumps(rows)},
      card: {json.dumps(page)} }} }}] : [200, {{ card: {json.dumps(page)}, part_reading: null }}]""", page)
    _click(chat, '#live-card [data-more="graded_size"]')
    chat.evaluate(f"""(() => {{ const i = [...document.querySelectorAll('#live-card [data-edit]')].find((e) => e.dataset.edit === {json.dumps(row['id'])});
      i.focus(); i.select(); }})()""")
    chat._send("Input.insertText", {"text": "-1"})
    _click(chat, "#live-card .lc-save")
    chat.wait_for("document.querySelector('#live-card .lc-why')", what="the row's words")
    got = chat.evaluate(READ)
    assert got["bad"] == [row["id"]] and got["why"] == [rows[0]["why"]] and got["off"], got
    set_viewport(chat, 420, 860)
    chat.settle(0.2)
    assert chat.evaluate(READ)["inside"], "nothing runs off a narrow page"
    _shot(chat, "card_lines_narrow", 420, 860)
    set_viewport(chat, 1440, 900)


def test_a_family_card_shows_its_range_and_says_to_ask_opus(chat):
    _server(chat, "(kind) => [500, {}]", FAMILY_FORM)
    got = chat.evaluate(READ)
    v = FAMILY_FORM["form"]["variables"][0]
    assert got["title"] == FAMILY_FORM["title"] and got["sub"] == "· 3 meshes" and got["goal"] == "Bracket v2", got
    assert got["sections"] == ["Variables", "Details"] and got["rows"] == [v["id"]], got
    rng = chat.evaluate("[...document.querySelectorAll('#live-card .lc-rv:not(.lc-colh) > span')].map((e) => e.textContent)")
    assert rng == ["Size", "3.5 mm", "1.786 mm", "3"], rng
    assert got["note"] == "To change these, ask Opus in the chat." and got["fields"] == 0, "nothing to edit here"
    assert got["details"] == FAMILY_FORM["rows"], "its meshes as the server said them"
    assert got["save"] is False and got["go"] == "Proceed" and not got["off"], got
    assert got["foot"] == "Only Proceed starts the meshes.", got
    _shot(chat, "card_family")


def _family_with_builds():
    """A family round a part as the server sends its card: what every mesh has, and what each has of its own."""
    from meshpipeline.application import card_builds as CB
    size = {"op": "size", "where": ["all"], "size_mm": 10}
    rest = [{"op": "flow", "direction": "+y"}, {"op": "layers", "where": ["all"], "count": 8, "first_height_mm": 0.05, "growth": 1.2},
            {"op": "graded_size", "from": ["F3"], "near_mm": 2, "far_mm": 10, "over_mm": 40}, {"op": "volume_mesher", "algorithm": "hxt"}]
    of = {"s": {"engine": "bodyfit"}, "purpose": "cfd", "facts": None, "flow": "external"}
    form = CF.family_form({"set": "Tube v1", "size_mm": 10, "plan": [{"scale": 1.4}, {"scale": 1.0}, {"scale": 0.7143}]}, of=of, builds=[
        (n, [{**size, "size_mm": round(10 * k, 3)}, *rest]) for n, k in (("Coarse", 1.4), ("Medium", 1.0), ("Fine", 0.7143))])
    far = [{**CF._setting(k, v, editable=True, unit="body lengths"), "lengths_mm": {"x": 60.0, "y": 60.0, "z": 60.0}}
           for k, v in (("domain.upstream", 10), ("domain.downstream", 20))]
    page = CF.page_form(CB.page(form, far))
    return {**FAMILY_FORM, "form": {**page, "revision": FAMILY_FORM["revision"]}}


def test_a_family_s_card_says_what_every_mesh_has_and_what_each_has_in_closed_lines(chat):
    card = _family_with_builds()
    _server(chat, "(kind) => [500, {}]", card)
    got = chat.evaluate(READ)
    assert got["sections"] == ["Variables", "Settings", "Details"] and got["fields"] == 0, got
    heads = "[...document.querySelectorAll('#live-card .lc-more')].map((e) => [e.dataset.more, e.getAttribute('aria-expanded')])"
    assert chat.evaluate(heads) == [["every", "false"], ["graded_size", "false"], ["domain", "false"], ["each", "false"]]
    _shot(chat, "card_family_closed")
    for line in ("every", "each"):
        _click(chat, f"#live-card [data-more='{line}']")
    chat.wait_for("document.querySelectorAll('#live-card .lc-more[aria-expanded=true]').length === 2", what="the lines to open")
    text = chat.evaluate("document.querySelector('#live-card .lc-body').innerText.replace(/\\s+/g, ' ')")
    for words in ("+y", "10 body lengths = 600 mm", "20 body lengths = 1200 mm", "14 mm", "7.143 mm", "Coarse", "Fine",
                  "does not use: Volume mesher"):
        assert words in text, (words, text)
    got = chat.evaluate(READ)
    assert got["fields"] == 0 and not got["off"] and not got["save"], "its rows are read, and changed through Opus"
    _shot(chat, "card_family_open")


def test_a_study_s_limits_are_read_on_its_card(chat):
    form = CF.study_form({"name": "Base size", "limits": [{"field": "cells", "op": "<=", "value": 30000}],
                          "vary": [{"field": "base_size_mm", "from": 3, "to": 6}]})
    _server(chat, "(kind) => [500, {}]", _card("study", "Study · Base size", form={**CF.page_form(form), "revision": 1}))
    assert chat.evaluate("document.querySelectorAll('#live-card .lc-rls input').length") == 0, "a field no Save takes"
    assert "30,000" in chat.evaluate("document.querySelector('#live-card .lc-rls').textContent")


def test_the_repair_choice_is_a_row_saved_with_the_card(chat):
    card = {**FORM, "repair": {"choice": "direct", "suggested": True, "why": "12 open edges and 3 gaps were found.",
                               "locked": False}}
    now = {**card, "revision": 5, "repair": {**card["repair"], "choice": "repair"}, "form": {**FORM["form"], "revision": 5}}
    _server(chat, f"""(kind) => kind === 'repair' ? [200, {{ card: {json.dumps(now)}, part_reading: null }}]
      : [200, {{ card: {json.dumps(now)}, part_reading: null }}]""", card)
    opts = chat.evaluate("[...document.querySelectorAll('#live-card [data-repair] option')].map((o) => o.textContent)")
    assert opts == ["Mesh directly", "Repair CAD first · suggested"], opts
    assert chat.evaluate("document.querySelector('#live-card .lc-hint').textContent") == card["repair"]["why"]
    got = _pick(chat, "#live-card [data-repair]", "Repair CAD first · suggested")
    assert got["changed"] == ["repair"] and got["save"] and got["off"] and _sent(chat) == [], "saved only with Save"
    _click(chat, "#live-card .lc-save")
    chat.wait_for("document.querySelector('#live-card').dataset.dirty === '0' && window.__sent.length", what="the Save")
    assert _sent(chat) == [["repair", {"id": card["id"], "revision": card["revision"], "choice": "repair"}]], _sent(chat)
    assert not chat.evaluate(READ)["off"]
    # a fixed choice is its words
    lock = _push(chat, {**now, "revision": 6, "repair": {"choice": "repair", "suggested": False, "locked": True,
                                                         "why": "This file needs a repair before it can be meshed."}})
    assert "repair" in lock["rows"] and chat.evaluate("!document.querySelector('#live-card [data-repair]')"), lock


def test_a_new_revision_from_opus_keeps_the_edits_it_did_not_touch(chat):
    _push(chat, FORM)
    _type(chat, "size.base", "2")
    _type(chat, "limit:min_quality", "0.3")
    # Opus changed the minimum shape meanwhile (its own turn): its value is the card's now; the size edit stands
    f = copy.deepcopy(FORM["form"])
    f["limits"][0]["value"] = 0.25
    f["saved"]["limit:min_quality"] = 0.25
    _turn(chat, "running")
    _push(chat, {**FORM, "revision": 5, "form": {**f, "revision": 5}})
    got = _turn(chat, "idle")
    assert got["changed"] == ["size.base"] and got["save"], got
    assert chat.evaluate("document.querySelector('#live-card [data-edit=\"limit:min_quality\"]').value") == "0.25"
    # a late push of the older revision changes nothing
    late = _push(chat, FORM)
    assert late["changed"] == ["size.base"], late
    # another card in its place starts clean
    other = _push(chat, {**FORM, "id": "c_other", "revision": 1})
    assert other["changed"] == [] and other["save"] is False, other


def test_while_opus_works_save_and_proceed_wait_and_come_back(chat):
    _push(chat, FORM)
    _type(chat, "size.base", "2")
    held = _turn(chat, "running")
    assert held["state"] == "updating" and held["word"] == "Updating…" and held["off"] and held["save"] is False, held
    back = _turn(chat, "idle")
    assert back["save"] is True and back["changed"] == ["size.base"], back


# ------------------------------------------------------------------------------------------------ the slot
def test_nothing_waits_nothing_there_and_the_old_bar_and_replaced_cards_are_gone(chat):
    got = chat.evaluate(READ)
    assert not got["shown"] and got["slots"] == 0, got
    assert chat.evaluate("!document.querySelector('#plan-bar, .ws-wait-hint, .ws-proceed')")
    root = REPO / "apps" / "console" / "public" / "static"
    for f in [*root.rglob("*.js"), *root.rglob("*.css")]:
        text = f.read_text(encoding="utf-8")
        for gone in ("or press Proceed.'", "replaces the waiting Proceed", "plan-bar", "wsx-replaced", "changeBar",
                     "lc-seg", "lc-opt", "chooseRepair", "MARK_MS"):
            assert gone not in text, f"{f.relative_to(REPO)} still has {gone!r}"
    for gone in ("chat/replaced.js", "studies/cards.js", "studies/waiting.js", "versions/cards.js"):
        assert not (REPO / "apps/console/public/static/js/workspace" / gone).exists(), gone


def test_the_reading_is_never_said_in_the_slot(chat):
    for reading in ({"state": "running", "why": "", "seconds": 0}, {"state": "done", "why": "", "seconds": 43}):
        got = _push(chat, None, reading)
        assert not got["shown"] and got["slots"] == 0, (reading, got)
    assert_clean(chat, "the slot while the part is read")


#: every reason the server closes Proceed for (application/card_press.held; the unit tests hold the list complete)
CLOSED = [CP.OPUS_ANSWERING, CP.OPUS_MISSED, CP.OLDER_PLAN, CP.READING_FIRST, CP.RUN_GOING, CP.UNIT_TO_OPUS, CP.UNIT_FIRST,
          CP.STUDY_GOING.format(name="Base size, 4 builds"), CARD.SET_UNIT,
          CARD.SET_OPENINGS.format(due="an inlet and an outlet"),
          CARD.PLAN_OF_OTHER.format(had="a flow around the part", now="a structural analysis")]


@pytest.mark.parametrize("why", CLOSED)
def test_a_closed_proceed_has_its_reason_beside_it(chat, why):
    box = chat.evaluate(READ)["boxTop"]
    got = _push(chat, {**PLAN, "can_approve": False, "missing": why})
    assert got["mode"] == "card" and got["foot"] == why and got["go"] == "Proceed" and got["off"], got
    assert got["word"] == "Proceed is closed" and got["above"] and got["boxTop"] == box and got["inside"], got
    # (in full, and never over the buttons)
    assert chat.evaluate("""(() => { const s = document.querySelector('#live-card .lc-says'), b = document.querySelector('#live-card .lc-save');
      return s.scrollWidth <= s.clientWidth + 1 && s.scrollHeight <= s.clientHeight + 1 && s.getBoundingClientRect().right <= b.getBoundingClientRect().left + 1; })()""")
    if why == CLOSED[-1]:
        _shot(chat, "card_closed_reason")
    opened = _push(chat, {**PLAN, "revision": 2})
    assert opened["foot"] == "Only Proceed starts the mesh." and not opened["off"], opened


def test_a_proceed_the_page_closes_by_itself_says_why_too(chat):
    _push(chat, PLAN)
    asked = _turn(chat, "running")
    assert asked["off"] and asked["foot"] == "Opus is still answering. The card may change.", asked
    done = _turn(chat, "idle")
    assert not done["off"] and done["foot"] == "Only Proceed starts the mesh.", done
    read = _push(chat, PLAN, {"state": "running", "why": "", "seconds": 3})
    assert read["off"] and read["foot"] == CP.READING_FIRST, read


def test_a_failed_reading_says_why(chat):
    got = _push(chat, None, {"state": "failed", "why": "The file has no solid bodies.", "seconds": 4})
    assert got["mode"] == "failed" and got["say"] == "The file has no solid bodies." and got["go"] is None, got


def test_a_plan_while_the_part_is_still_read_waits_for_it(chat):
    _push(chat, None, {"state": "running", "why": "", "seconds": 0})
    got = _push(chat, PLAN)
    assert got["mode"] == "card" and got["word"] == "Still reading your part…" and got["off"], got
    read = _push(chat, PLAN, {"state": "done", "why": "", "seconds": 40})
    assert read["mode"] == "card" and read["word"] == "Waits for Proceed" and not read["off"], read


#: a part whose basics are read while the rest is measured, and the same part once it is (GET /chat/card part_reading)
BASICS = {"state": "running", "why": "", "seconds": 9, "basics": True, "waiting": ["wall thickness", "narrow gaps"], "reply_key": None}
READ_ALL = {**BASICS, "state": "done", "seconds": 140, "waiting": []}
STILL = "Still measuring wall thickness and narrow gaps. Proceed does not wait for it."
#: where the card and its Proceed stand on the page
PLACE = """(() => { const r = (s) => { const b = document.querySelector(s).getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom].map(Math.round); };
  return { card: r('#live-card'), go: r('#live-card .lc-go'), box: r('#input-inner') }; })()"""


def test_proceed_opens_with_the_basics_and_what_is_still_measured_is_said_once_beside_it(chat):
    _push(chat, None, {**BASICS, "basics": False, "waiting": []})
    held = _push(chat, FORM)
    assert held["word"] == "Still reading your part…" and held["off"], held
    got = _push(chat, FORM, BASICS)
    assert got["word"] == "Waits for Proceed" and not got["off"] and got["foot"] == STILL, got
    said = chat.evaluate("document.body.innerText.toLowerCase().split('still measuring').length - 1")
    assert said == 1, "said once"
    _shot(chat, "card_still_measuring")
    before = chat.evaluate(PLACE)
    done = _push(chat, FORM, READ_ALL)
    assert done["foot"] == "Only Proceed starts the mesh." and not done["off"], done
    assert chat.evaluate(PLACE) == before, "nothing on the page moves when the last of it is measured"
    # (a longer list is a count beside the buttons, the whole of it on hover: the card keeps its height)
    many = _push(chat, FORM, {**BASICS, "waiting": ["wall thickness", "narrow gaps", "where bodies touch"]})
    assert many["foot"] == "Still measuring wall thickness and 2 more. Proceed does not wait for it.", many
    assert chat.evaluate("document.querySelector('#live-card .lc-says').title") == \
        "Still measuring wall thickness, narrow gaps and where bodies touch"
    assert chat.evaluate(PLACE) == before
    assert_clean(chat, "a card on the basics")


def test_a_card_can_be_started_while_the_rest_is_measured(chat):
    done = {**FORM, "state": "approved", "can_approve": False, "started": {"job_id": None, "study_id": None}}
    _server(chat, f"(kind) => kind === 'approve' ? [200, {json.dumps({'card': done, 'reply': 'Started.', 'job_id': None, 'study_id': None, 'change_of': None})}]"
            f" : [200, {json.dumps({'card': FORM, 'part_reading': BASICS})}]", FORM)
    chat.evaluate("window.__C.refreshCard('mock-wing')")
    chat.wait_for(f"document.querySelector('#live-card .lc-says').textContent === {json.dumps(STILL)}", what="the reading's own line")
    _click(chat, "#live-card .lc-go")
    chat.wait_for("!document.getElementById('live-card')", what="the card to be started")
    assert _sent(chat) == [["approve", {"id": FORM["id"], "revision": FORM["revision"]}]], _sent(chat)


def test_what_could_not_be_measured_is_said_and_holds_nothing_back(chat):
    # (the server's reason is about its own program: the page says what is not known, and that the mesh does not hang on it)
    failed = {**BASICS, "state": "failed", "why": "the program reading the part ended without an answer, 3 times"}
    what = "Wall thickness and narrow gaps could not be measured. The mesh can still be built."
    got = _push(chat, FORM, failed)
    assert got["mode"] == "card" and got["foot"] == what and not got["off"], got
    alone = _push(chat, None, failed)
    assert alone["mode"] == "failed" and alone["say"] == what, alone
    assert not _push(chat, None, {**failed, "waiting": []})["shown"], "the part is known: it is never said as not read"


def test_a_card_asked_for_again_and_again_is_not_drawn_again(chat):
    """The page asks for the card every few seconds while the part is measured: the same answer touches nothing."""
    _push(chat, FORM, BASICS)
    set_viewport(chat, 1440, 520)
    chat.evaluate("""(() => { const b = document.querySelector('#live-card .lc-body'); b.dataset.same = '1'; b.scrollTop = 60;
      document.querySelector('#live-card .lc-go').dataset.same = '1'; })()""")
    at = chat.evaluate("document.querySelector('#live-card .lc-body').scrollTop")
    for seconds in (13, 17):
        _push(chat, FORM, {**BASICS, "seconds": seconds})
    same = "[document.querySelector('#live-card .lc-body').dataset.same, document.querySelector('#live-card .lc-go').dataset.same]"
    assert chat.evaluate(same) == ["1", "1"] and chat.evaluate("document.querySelector('#live-card .lc-body').scrollTop") == at
    # the reading's own line is followed all the same
    assert _push(chat, FORM, READ_ALL)["foot"] == "Only Proceed starts the mesh." and chat.evaluate(same) == ["1", "1"]
    set_viewport(chat, 1440, 900)


def _measured_more(card, rev):
    """The card's next revision with nobody having asked Opus: more of the part was measured, so a row came on top and
    another has a value it did not have."""
    f = copy.deepcopy(card["form"])
    f["settings"].insert(0, {**copy.deepcopy(f["settings"][0]), "id": "part.new", "key": "part.new", "label": "Measured", "value": 7.5,
                             "editable": False})
    f["saved"]["part.new"] = 7.5
    base = next(r for r in f["settings"] if r["id"] == "size.base")
    base["value"] = f["saved"]["size.base"] = 9.0
    return {**card, "revision": rev, "form": {**f, "revision": rev}}


def test_a_later_fact_never_changes_a_row_the_user_touched_and_the_rows_in_sight_stay_put(chat):
    _push(chat, FORM, BASICS)
    set_viewport(chat, 1440, 520)
    _type(chat, "size.base", "2.5")
    chat.evaluate("document.querySelector('#live-card .lc-body').scrollTop = 80")
    first = """(() => { const b = document.querySelector('#live-card .lc-body'), t = b.getBoundingClientRect().top;
      const r = [...b.querySelectorAll('[data-row]')].find((x) => x.getBoundingClientRect().bottom > t); return [r.dataset.row, Math.round(r.getBoundingClientRect().top - t)]; })()"""
    before = chat.evaluate(first)
    got = _push(chat, _measured_more(FORM, FORM["revision"] + 1), READ_ALL)
    assert got["changed"] == ["size.base"] and got["save"] and "part.new" in got["rows"], got
    assert chat.evaluate("document.querySelector('#live-card [data-edit=\"size.base\"]').value") == "2.5", "theirs still"
    assert chat.evaluate("document.activeElement.dataset.edit") == "size.base", "the field in hand keeps the keys"
    assert chat.evaluate(first) == before, "a row that comes above moves nothing under the eyes"
    set_viewport(chat, 1440, 900)


def test_a_press_under_way_ends_on_the_card_it_began_on(chat):
    now = _measured_more(FORM, FORM["revision"] + 1)
    _server(chat, f"(kind) => [409, {json.dumps({'detail': {'message': OLD_CARD, 'card': now}})}]", FORM)
    x, y = chat.evaluate("""(() => { const r = document.querySelector('#live-card .lc-go').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()""")
    mouse = {"x": x, "y": y, "button": "left", "clickCount": 1}
    chat._send("Input.dispatchMouseEvent", {"type": "mousePressed", **mouse})
    chat.evaluate(f"window.__C.noteCard({json.dumps(now)})")                   # (more was measured with the button down)
    assert "part.new" not in chat.evaluate(READ)["rows"]
    chat._send("Input.dispatchMouseEvent", {"type": "mouseReleased", **mouse})
    chat.wait_for("window.__sent.some((s) => s[0] === 'approve')", what="the press")
    # it is the card that was on screen, so the server says it has changed since, and shows it
    assert _sent(chat)[0] == ["approve", {"id": FORM["id"], "revision": FORM["revision"]}], _sent(chat)
    chat.wait_for("document.querySelector('#live-card .lc-says').textContent.includes('changed since')", what="the one line")
    got = chat.evaluate(READ)
    assert "part.new" in got["rows"] and not got["off"], got


def test_proceed_sends_the_card_and_the_approved_card_is_the_record_with_the_run_after_it(chat):
    done = {**FAMILY, "state": "approved", "can_approve": False, "started": {"job_id": None, "study_id": "r_7"}}
    _server(chat, f"""(kind) => [200, {json.dumps({'card': done, 'reply': 'The mesh family has started.', 'job_id': None,
      'study_id': 'r_7', 'change_of': None})}]""", FAMILY)
    before = chat.evaluate(READ)["chat"]
    chat.evaluate("document.querySelector('#live-card .lc-go').click()")
    pressed = chat.evaluate(READ)
    assert pressed["word"] == "Starting…" and pressed["off"], pressed
    chat.evaluate("document.querySelector('#live-card .lc-go').click()")         # a second click does nothing
    chat.wait_for("!document.getElementById('live-card')", what="the slot to be empty")
    got = chat.evaluate(READ)
    assert _sent(chat) == [["approve", {"id": "c_1", "revision": 1}]], "one press, the card's id and revision"
    assert got["chat"] == [*before, "record", "other"] and got["slots"] == 0, got
    rec = chat.evaluate("""(() => { const e = [...document.querySelectorAll('#cc > .lc-record')].filter((x) => x.checkVisibility()).at(-1);
      return { title: e.querySelector('.lc-title').textContent, word: e.querySelector('.lc-state').textContent,
        link: e.querySelector('.lc-link').textContent }; })()""")
    assert rec == {"title": "Mesh family", "word": "Approved", "link": "Show the study"}, rec
    assert_clean(chat, "an approved card")


def test_a_press_on_an_older_revision_starts_nothing_and_shows_the_card_as_it_is_now(chat):
    now = {**FORM, "revision": 5, "form": {**FORM["form"], "revision": 5}}
    _server(chat, f"(kind) => [409, {json.dumps({'detail': {'message': OLD_CARD, 'card': now}})}]", FORM)
    before = chat.evaluate(READ)["chat"]
    chat.evaluate("document.querySelector('#live-card .lc-go').click()")
    chat.wait_for("document.querySelector('#live-card .lc-says').textContent.includes('changed since')", what="the one line")
    got = chat.evaluate(READ)
    assert got["foot"] == OLD_CARD and not got["off"] and got["chat"] == before, got
    assert chat.evaluate("window.__C.liveCard().revision") == 5


def test_typed_words_never_press_or_save_the_card(chat):
    _server(chat, "(kind) => [500, {}]", FORM)
    chat.evaluate("""(async () => { const inp = document.getElementById('chat-input'); inp.disabled = false;
      for (const t of ['Proceed', 'save it']) { inp.value = t; inp.dispatchEvent(new Event('input'));
        document.getElementById('send-btn').click(); await new Promise((r) => setTimeout(r, 900)); } })()""", timeout=30)
    assert _sent(chat) == []
    assert chat.evaluate(READ)["shown"]


def test_a_card_that_may_not_have_the_message_opus_was_stopped_on_says_so_and_its_press_says_it_was_seen(chat):
    from meshpipeline.application.card_press import OPUS_STOPPED
    noted = {**PLAN, "note": OPUS_STOPPED}
    done = {**PLAN, "state": "approved", "can_approve": False, "started": {"job_id": None, "study_id": None}}
    # the page still has the card from before the stop: its press starts nothing, and the card says why
    _server(chat, f"""(kind, body) => kind !== 'approve' ? [200, {{ card: {json.dumps(noted)}, part_reading: null }}]
      : body.noted ? [200, {{ card: {json.dumps(done)}, reply: '', job_id: null, study_id: null, change_of: null }}]
      : [409, {{ detail: {{ message: {json.dumps(OPUS_STOPPED)}, card: {json.dumps(noted)} }} }}]""", PLAN)
    _click(chat, "#live-card .lc-go")
    chat.wait_for(f"document.querySelector('#live-card .lc-says').textContent === {json.dumps(OPUS_STOPPED)}", what="the note")
    got = chat.evaluate(READ)
    assert not got["off"] and got["word"] == "Waits for Proceed", "it holds nothing back"
    _shot(chat, "card_stopped_note")
    _click(chat, "#live-card .lc-go")
    chat.wait_for("!document.querySelector('#live-card') || !document.querySelector('#live-card').checkVisibility()", what="the start")
    assert _sent(chat) == [["approve", {"id": PLAN["id"], "revision": 1}], ["approve", {"id": PLAN["id"], "revision": 1, "noted": True}]]


def test_a_started_plan_is_changed_for_the_next_run_from_its_record_once_its_run_is_over(chat):
    done = {**FORM, "state": "approved", "can_approve": False, "can_change": False, "started": {"job_id": "j-1", "study_id": None}}
    over = {**done, "can_change": True}
    again = {**FORM, "id": "c_next", "revision": 1, "form": {**FORM["form"], "revision": 1}}
    _server(chat, f"(kind) => [200, {{ card: kind === 'change' ? (window.__now = {json.dumps(again)}) : window.__now, part_reading: null }}]", FORM)

    def told(card):
        chat.evaluate(f"window.__C.noteCard(window.__now = {json.dumps(card)})")
        chat.settle(0.3)
    links = "[...document.querySelectorAll('#cc .lc-record .lc-link')].map((b) => b.textContent)"
    told(done)
    assert chat.evaluate(READ)["shown"] is False and chat.evaluate(links) == [], "its run is still going"
    told(over)
    assert chat.evaluate(links) == ["Change"] and chat.evaluate(READ)["chat"].count("record") == 1
    _shot(chat, "card_change")
    _click(chat, "#cc .lc-record .lc-link")
    chat.wait_for("document.querySelector('#live-card') && document.querySelector('#live-card').checkVisibility()", what="the card")
    got = chat.evaluate(READ)
    assert _sent(chat) == [["change", {"id": FORM["id"], "revision": FORM["revision"]}]], _sent(chat)
    assert got["go"] == "Proceed" and not got["off"] and got["rows"] and got["chat"].count("record") == 1, got
    assert chat.evaluate(links) == [], "the one that waits is above the box now"
    # and its rows are changed as before the first run
    base = next(r["id"] for r in FORM["form"]["settings"] if r["key"] == "size.base")
    got = _type(chat, base, "7")
    assert got["changed"] == [base] and got["save"] and got["off"], got
    # refused (another run started meanwhile): the server's line, the card as it now is
    told(over)
    chat.evaluate(f"""window.__answer = (kind) => kind === 'change' ? [409, {{ detail: {{ message: 'A run is going.', card: {json.dumps(done)} }} }}]
      : [200, {{ card: {json.dumps(done)}, part_reading: null }}]""")
    _click(chat, "#cc .lc-record .lc-link")
    chat.wait_for("document.body.innerText.includes('A run is going.')", what="the server's line")
    assert chat.evaluate(links) == [] and chat.evaluate(READ)["shown"] is False
    assert not chat.page_errors, chat.page_errors


def test_the_run_of_a_reviewed_repair_offers_its_plan_for_the_next_run(chat):
    over = _card("repair", "After the repair · Single mesh", state="approved", can_approve=False, can_change=True)
    chat.evaluate(f"import('/static/js/shell/composer.js').then((c) => c.noteCard({json.dumps(over)}))")
    chat.settle(0.3)
    assert chat.evaluate("[...document.querySelectorAll('#cc .lc-record .lc-link')].map((b) => b.textContent)") == ["Change"]
    assert not chat.page_errors, chat.page_errors


def test_a_reload_shows_the_approved_card_where_the_word_proceed_is_stored(chat):
    card = {**{k: FAMILY[k] for k in ("kind", "ref", "title", "rows")}, "more": 0, "buttons": [], "state": "approved"}
    waited = {**card, "state": "waiting", "buttons": ["proceed"]}
    got = chat.evaluate(f"""(async () => {{
      const {{ Stage }} = await import('/static/js/render/stage.js');
      document.getElementById('cc').replaceChildren();
      const say = (content, cards) => Stage.chat('assistant', content, undefined, {{ msg: {{ role: 'assistant', content, cards }} }});
      say('Here is the family.', [{json.dumps(waited)}]);
      say('', [{json.dumps(card)}]);
      Stage.chat('user', 'Proceed');
      say('The mesh family has started.', []);
      await new Promise((r) => setTimeout(r, 150));
      return [...document.querySelectorAll('#cc > *')].filter((e) => e.checkVisibility() && e.getBoundingClientRect().height > 0)
        .map((e) => e.classList.contains('lc-record') ? 'record' : e.classList.contains('im-card') ? 'card'
          : e.classList.contains('user') ? 'user' : (e.querySelector('.txt') || e).textContent.trim());
    }})()""")
    assert [g for g in got if g] == ["Here is the family.", "record", "The mesh family has started."], got


@pytest.mark.parametrize(("kind", "title"), [("plan", "Single mesh"), ("family", "Mesh family"), ("study", "Study · Base size"),
                                             ("version", "Version · Wing v1.2"), ("change", "Change to the delivered mesh"),
                                             ("repair", "After the repair · Single mesh")])
def test_every_kind_is_the_same_card(chat, kind, title):
    got = _push(chat, _card(kind, title))
    assert (got["title"], got["go"], got["save"], got["state"]) == (title, "Proceed", False, "ready"), got
    assert got["sections"] == ["Details"] and len(got["details"]) == 4, "a card with no form: its rows, as sent"


def test_the_card_fits_a_narrow_chat(chat):
    _push(chat, FORM)
    chat._send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    edge = """(async (key) => { const e = document.querySelector('.ws-chat-edge'); for (let i = 0; i < 120; i++)
      e.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true })); await new Promise((r) => setTimeout(r, 300)); })"""
    try:
        chat.settle(0.3)
        wide = chat.evaluate(READ)["width"]
        chat.evaluate(edge + "('ArrowLeft')")
        got = chat.evaluate(READ)
        assert got["width"] < wide and got["inside"] and got["go"] == "Proceed" and got["above"], (wide, got)
        fits = """(() => { const c = document.querySelector('#live-card').getBoundingClientRect();
          return [...document.querySelectorAll('#live-card :is(.lc-title,.lc-save,.lc-go,.lc-num,.lc-sel,.lc-x,.lc-file)')]
            .filter((e) => e.checkVisibility()).filter((e) => { const r = e.getBoundingClientRect();
              return r.left < c.left - 1 || r.right > c.right + 1; }).map((e) => e.className); })()"""
        assert chat.evaluate(fits) == []
        if SHOTS:
            screenshot(chat, "card_narrow_1280.png")
    finally:
        chat.evaluate("""(() => { const e = document.querySelector('.ws-chat-edge'); for (let i = 0; i < 8; i++)
          e.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })); })()""")
        set_viewport(chat, 1440, 900)


#: a finished family of four (extend_family added "Finer"; 20 Dec): every member row names its build, the others none
FOUR = {"kind": "family", "ref": "st_9", "title": "Shaft family", "more": 0, "buttons": [], "state": "approved",
        "rows": [["Coarse", "#5 \u00b7 18 k cells \u00b7 h 2.1 mm \u00b7 worst shape 0.31"],
                 ["Medium", "#2 \u00b7 57 k cells \u00b7 h 1.4 mm \u00b7 worst shape 0.33"],
                 ["Fine", "#3 \u00b7 177 k cells \u00b7 h 0.97 mm \u00b7 worst shape 0.34"],
                 ["Finer", "#8 \u00b7 520 k cells \u00b7 h 0.68 mm \u00b7 worst shape 0.35"],
                 ["Extra fine", "build #9 was not delivered"],
                 ["Ratio", "1.44 \u00b7 1.45 \u00b7 1.43"], ["Saved as", "Shaft family v1 (4 of 5)"]]}


def test_a_finished_familys_link_compares_every_member_it_delivered(chat):
    chat.evaluate(f"""import('/static/js/workspace/registry.js').then((r) => r.emitPush({{status: 'card', card:
      {json.dumps(FOUR)}}}))""")
    chat.settle(0.2)
    link = "[...document.querySelectorAll('#cc > .lc-record')].filter((e) => e.checkVisibility()).at(-1).querySelector('.lc-link')"
    assert chat.evaluate(f"{link}.textContent") == "Compare the meshes"
    chat.evaluate("""import('/static/js/workspace/registry.js').then((r) => { window.__opened = [];
      r._bindFrame({ open: (id, args) => window.__opened.push([id, args]) }); })""")
    chat.evaluate(f"{link}.click()")
    chat.settle(0.1)
    assert chat.evaluate("window.__opened") == [["compare", {"builds": [5, 2, 3, 8]}]]


#: the same family as the server writes it now (wave 10): rows name each mesh the build picker's way, never "#n", and
#: the card carries the delivered meshes' ledger numbers in `builds`
NAMED = {**FOUR, "ref": "st_10", "builds": [5, 2, 3, 8],
         "rows": [["Coarse", "Build 2 \u00b7 Coarse \u00b7 18 k cells"], ["Medium", "Build 2 \u00b7 Medium \u00b7 57 k cells"],
                  ["Fine", "Build 2 \u00b7 Fine \u00b7 177 k cells"], ["Finer", "Build 2 \u00b7 Finer \u00b7 520 k cells"],
                  ["Extra fine", "Build 2 \u00b7 Extra fine was not delivered"], ["Saved as", "Shaft family v1 (4 of 5)"]]}


def test_a_family_card_named_the_pickers_way_compares_the_builds_it_carries(chat):
    chat.evaluate(f"""import('/static/js/workspace/registry.js').then((r) => r.emitPush({{status: 'card', card:
      {json.dumps(NAMED)}}}))""")
    chat.settle(0.2)
    link = "[...document.querySelectorAll('#cc > .lc-record')].filter((e) => e.checkVisibility()).at(-1).querySelector('.lc-link')"
    assert chat.evaluate(f"{link}.textContent") == "Compare the meshes"
    chat.evaluate("""import('/static/js/workspace/registry.js').then((r) => { window.__opened = [];
      r._bindFrame({ open: (id, args) => window.__opened.push([id, args]) }); })""")
    chat.evaluate(f"{link}.click()")
    chat.settle(0.1)
    assert chat.evaluate("window.__opened") == [["compare", {"builds": [5, 2, 3, 8]}]]
    shown = chat.evaluate("[...document.querySelectorAll('#cc > .lc-record')].at(-1).textContent")
    assert "Build 2 \u00b7 Medium" in shown and "#" not in shown, shown


def test_the_card_is_minimized_to_a_bar_and_a_click_on_the_bar_opens_it(chat):
    """Areen, 21 Dec: "theres no option to minimize it ... its blocking the chat"."""
    _push(chat, FORM)
    full = chat.evaluate("document.getElementById('live-card').offsetHeight")
    _type(chat, "size.base", "7")
    _click(chat, "#live-card .lc-min")
    bar = chat.evaluate("""(() => { const e = document.getElementById('live-card');
        return [e.offsetHeight, !!e.querySelector('.lc-body, .lc-go, .lc-save'), e.querySelector('.lc-title').textContent.length > 0,
                e.querySelector('.lc-min').getAttribute('aria-label')]; })()""")
    assert bar[0] < 60 and bar[0] < full / 3 and bar[1:] == [False, True, "Open the card"], (bar, full)
    _shot(chat, "minimized")
    # a new revision while it is minimized leaves it minimized
    _push(chat, {**FORM, "revision": FORM["revision"] + 1})
    assert chat.evaluate("!document.querySelector('#live-card .lc-body')")
    _click(chat, "#live-card .lc-top")
    assert chat.evaluate("document.querySelector('#live-card [data-edit=\"size.base\"]').value") == "7"   # what was typed stays
    assert chat.evaluate("document.querySelectorAll('#live-card .lc-go').length") == 1
