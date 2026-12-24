// Responsibility: Package 02's share of the chat (spec F2), in the reference chat's shape: the build and step cards,
// the viewer card for what Opus showed, the step lines each Opus reply keeps, the question card with its answer, the
// "About #N" line on the message a context went with, plain messages (no "Hexera" / "You" name above them), a running
// study's Stop (Opus's own turn is the composer's, render/thinking.js), and the one slot right above the chat box:
// the part being read, the one thing missing, and the one live card that waits for the user's Proceed, with its record
// in the conversation once approved (live_card.js).
// Boundaries: it plugs in only through workspace/registry.js and api/workspace.js (no fetch of its own); markup comes
// from fact_card.js and step_lines.js, the buttons from controls.js. Loaded by workspace/plugins.js.

import {
  chat, css, currentPart, drawCard, emitPush, getContext, onChoice, onHistoryMessage, onPush, openWindow, registerCard,
} from "../registry.js";
import * as workspaceApi from "../../api/workspace.js";
import { renderFactCard } from "./fact_card.js";
import { plotFacts, renderViewCard } from "./view_card.js";
import { aboutHtml, answeredHtml, drawSteps } from "./step_lines.js";
import { mountControls } from "./controls.js";
import { createLiveCard, drawRecord, recordOf } from "./live_card.js";
import { renderPicture } from "./picture.js";

css("ws_chat.css");

/* ------------------------------------------------------------------ cards */
const factCard = {
  render: (el, card) => renderFactCard(el, card),
  // "N more": the whole build, in the Builds window
  onButton: (name, card) => { if (name === "more" && card && card.ref != null) openWindow("builds", { builds: [card.ref] }); },
};
registerCard("build", factCard);
registerCard("step", factCard);
/* A PICTURE OPUS DREW AND POSTED (engineer/ws_tools/pictures): the image in the reply, as in any chat (picture.js) */
registerCard("picture", { render: (el, card) => renderPicture(el, card) });

/* ------------------------------------------------------------------ the one slot above the chat box */
/* ONE THING AT A TIME right above the chat box (live_card.js): the part being read, the one thing missing, or the plan
   that waits for the user, as a form. Its edits stay on the page until its Save (shell/composer.saveCardEdits: the same
   card's next revision, nothing in the chat); its Proceed is the only thing that starts anything: the press goes with
   the card's id and revision (shell/composer.pressCard), and the server says whether that is still the card; a Save or
   a press that did not take says why on the card itself, a value that can't work on its own row. */
const PROCEED = "Proceed";
const live = createLiveCard(() => document.getElementById("input-bar"), {
  press: async (card) => { let why = ""; await chat.press({ seen: card }, (line) => { why = line; }); return why; },
  save: (edits) => chat.save(edits),
  atWork: (rows) => chat.atWork(rows),
  part: { away: chat.part.away, show: () => { openWindow("viewer"); chat.part.show(); } },
});
/* a mesh or the part taking the Viewer: the card offers the part while it is away */
{
  const wb = document.getElementById("workbench");
  if (wb) new MutationObserver(() => live.look()).observe(wb, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
}
/* a press stored as the word "Proceed" after its card (an older conversation): the record says it, so it is not shown */
function hideProceed(list) {
  for (const el of list.querySelectorAll(":scope > .im.user:not(.lc-said)")) {
    const said = el.querySelector(".bub"), by = el.previousElementSibling;
    if (said && by && said.textContent.trim() === PROCEED && by.dataset.cardState === "approved") el.classList.add("lc-said");
  }
}
/* A FINISHED FAMILY'S MESHES: the builds that stand for its members, after any rebuild, coarse to fine - the card's
 * `builds` (version_service.family_card_done, from the record; its rows name them the picker's way, "Build 2 ·
 * Medium · 18 k cells", never "#n"). Its link compares those, never the first round's builds; a card still to approve
 * names no build and shows the study. A card kept before `builds` was sent is read from its rows ("#5 · 18 k cells"). */
const familyBuilds = (card) => (Array.isArray(card.builds) && card.builds.length
  ? [...new Set(card.builds.map(Number).filter(Number.isInteger))]
  : [...new Set((card.rows || [])           // (a card kept before the server sent `builds`: its rows began "#n")
    .map((r) => /^#(\d+)(?:\s|$)/.exec(String(r[1] || "")))
    .filter(Boolean).map((m) => Number(m[1])))]);
const LINKS = {
  family: (card) => {
    const builds = familyBuilds(card);
    return builds.length >= 2 ? { text: "Compare the meshes", open: () => openWindow("compare", { builds }) }
      : { text: "Show the study", open: () => openWindow("study", { study: card.ref }) };
  },
  version: (card) => ({ text: "Open in Versions", open: () => openWindow("versions", { version: card.ref }) }),
};
/* THE STARTED CARD WHOSE RUN IS OVER, changed for the next run: "Change" on its record, the newest plan's (the server says
   when: LiveCard.can_change). The same plan then waits again above the chat box, with its part on screen. */
let _changes = null;
const CHANGE = { text: "Change", open: () => { openWindow("viewer"); chat.change(); } };
function offerChange(card) {
  const was = _changes;
  _changes = null;
  if (card && card.can_change) {
    // (a repair's review takes the plan's place on the card: its run is that plan's)
    const plans = () => [...document.querySelectorAll('#cc > .lc-record[data-card-state="approved"]:is([data-card-kind="plan"], [data-card-kind="repair"])')];
    if (!plans().length) keepRecord(card);
    _changes = plans().pop() || null;
  }
  for (const el of new Set([was, _changes])) if (el && el.lcDraw) el.lcDraw();
}
const record = { render: (el, card) => drawRecord(el, card, { link: (c, at) => (at === _changes ? CHANGE
  : c.ref != null && LINKS[c.kind] ? LINKS[c.kind](c) : null) }) };
for (const kind of ["plan", "family", "version", "change", "repair"]) registerCard(kind, record);      // (a study's: studies/install.js)

/* the record of what was approved, where the conversation is now: once, however often it is said */
function keepRecord(card) {
  const list = document.getElementById("cc");
  if (!list || !card || recordOf(card)) return;
  const el = document.createElement("div");
  el.className = "im assistant im-card";
  el.dataset.cardKind = String(card.kind || "");
  if (card.ref != null) el.dataset.cardRef = String(card.ref);
  list.appendChild(el);
  drawCard(el, { ...card, state: "approved" });
  el.scrollIntoView({ block: "nearest" });
}
/* the part's card and reading as the composer last had them (composer.noteCard: every answer, the card read, the
   upload). One that waited here and is approved now goes into the conversation as the record, and the slot is empty
   until there is a new plan; an approved one read on a reload is in the conversation already, from the history */
function slot(msg) {
  if (!msg || !("card" in msg)) return;
  const card = msg.card || null, was = live.card();
  if (card && card.state === "approved") {
    if (was && was.id === card.id) keepRecord(card);
    live.show({ ...msg, card: null });
  } else live.show(msg);
  offerChange(card);
}
onPush("live_card", slot);
chat.onTurnState((state) => live.turn(state));
// (this package loads after the page has opened a part: the slot starts from what the composer holds)
if (typeof chat.card === "function") slot(chat.card());

/* ------------------------------------------------------------------ the message's own extras */
/* the user's message right above an Opus message (cards between are passed over) */
function userAbove(el) {
  let p = el && el.previousElementSibling;
  while (p && (p.classList.contains("im-card") || p.classList.contains("qc"))) p = p.previousElementSibling;
  return p && p.classList.contains("im") && p.classList.contains("user") ? p : null;
}

function drawAbout(userEl, ctx) {
  if (!userEl || userEl.querySelector(".wsx-about")) return;
  const html = aboutHtml(ctx);
  if (!html) return;
  const who = userEl.querySelector(":scope > .who");
  if (who) who.insertAdjacentHTML("afterend", html);
  else userEl.insertAdjacentHTML("afterbegin", html);
}

/* ------------------------------------------------------------------ the viewer card */
/* what Opus showed in a window: drawn where the conversation is when the push comes, and after its reply on a reload
   (8.8 `views`); a show drawn live is not drawn again when its reply lists it */
const _liveViews = new Map();
let _again = false;
const viewKey = (show) => JSON.stringify(show || {});

function viewEl(show) {
  const c = document.createElement("div");
  c.className = "im assistant im-card wsx-view-card";
  renderViewCard(c, show);
  // a plot: its limit and best point, once the part's series is read (the card is drawn at once without them)
  if (show && show.window === "plot") {
    plotFacts(show, { sid: currentPart().sid, api: workspaceApi })
      .then((facts) => { if (facts) renderViewCard(c, show, facts); })
      .catch(() => {});
  }
  c.addEventListener("click", (ev) => {
    const b = ev.target && ev.target.closest && ev.target.closest('[data-button="show_again"]');
    if (!b) return;
    _again = true;                               // shown again through the frame, not drawn again in the chat
    try { emitPush({ status: "view", show }); } finally { _again = false; }
  });
  return c;
}

onPush("view", (msg) => {
  const show = msg && msg.show;
  const list = document.getElementById("cc");
  if (_again || !show || !list) return;
  const k = viewKey(show);
  _liveViews.set(k, (_liveViews.get(k) || 0) + 1);
  list.appendChild(viewEl(show));
});

function drawViews(el, views) {
  let at = el;
  for (const show of Array.isArray(views) ? views : []) {
    const k = viewKey(show);
    const n = _liveViews.get(k) || 0;
    if (n) { if (n > 1) _liveViews.set(k, n - 1); else _liveViews.delete(k); continue; }
    const c = viewEl(show);
    at.after(c);
    at = c;
  }
}

/* ONE ORDER, LIVE AND ON A RELOAD (the reference chat's): the step lines, then the turn's cards, then Opus's words.
   Live, the cards come before the reply, so its step lines move up above them; on a reload the cards are drawn after
   the message, so its words (and its question card) move down below them. */
const isCard = (n) => Boolean(n && n.classList && (n.classList.contains("im-card") || n.classList.contains("wsx-view-card")));
function arrange(el) {
  if (!el || !el.isConnected || el.dataset.wsxArranged) return;
  el.dataset.wsxArranged = "";
  let first = null;
  for (let p = el.previousElementSibling; p && (isCard(p) || p.classList.contains("im-pending")); p = p.previousElementSibling) {
    if (isCard(p)) first = p;
  }
  const steps = el.querySelector(":scope > .wsx-steps");
  if (first) {
    if (!steps) return;
    const lead = document.createElement("div");
    lead.className = "im assistant wsx-lead";
    lead.appendChild(steps);
    first.before(lead);
    return;
  }
  let last = null;
  for (let n = el.nextElementSibling; isCard(n); n = n.nextElementSibling) last = n;
  const words = [...el.children].filter((c) => c.matches(".txt, .wsx-asked"));
  if (!last || !words.length) return;
  const tail = document.createElement("div");
  tail.className = "im assistant wsx-tail";
  tail.append(...words);
  last.after(tail);
  if (!steps) el.classList.add("wsx-emptied");        // (nothing of it left to show above the cards)
}

onHistoryMessage((msg, el) => {
  if (!msg || !el) return;
  drawSteps(el, msg.steps, msg.thought_s);
  if (msg.views) drawViews(el, msg.views);
  if (msg.about) drawAbout(userAbove(el), msg.about);
  // (after the page has drawn the message's cards and its answer: the same task, before anything is painted)
  queueMicrotask(() => arrange(el));
});

/* THE QUESTION CARD: the question and "You answered: …" - on a reload under the Opus message that asked, live in
   place of the buttons. The question's own words drawn just above it are not said twice. */
const same = (a, b) => String(a || "").replace(/\s+/g, " ").trim() === String(b || "").replace(/\s+/g, " ").trim();
function hideAsked(msgEl, question) {
  const txt = msgEl && msgEl.querySelector(":scope > .txt");
  if (txt && question && same(txt.textContent, question)) txt.classList.add("wsx-said-in-card");
}

onChoice((info, el) => {
  if (!info || !el || info.answer == null || info.answer === "") return;
  const html = answeredHtml(info.answer, info.question);
  if (!html) return;
  if (el.classList.contains("qc")) {            // the buttons the user just pressed: the card takes their place
    el.classList.add("wsx-picked");
    el.innerHTML = html;
    const asked = el.previousElementSibling;
    if (asked && asked.classList.contains("assistant")) hideAsked(asked, info.question);
    return;
  }
  if (el.querySelector(":scope > .wsx-asked")) return;
  const txt = el.querySelector(":scope > .txt");
  if (txt) txt.insertAdjacentHTML("afterend", html);
  else el.insertAdjacentHTML("beforeend", html);
  hideAsked(el, info.question);
});

/* ------------------------------------------------------------------ plain messages */
/* the reference chat names nobody above a message: the plain "Hexera" and "You" names are hidden (ws_chat.css); any
   other name line ("Hexera · your request, as understood") says something, and stays */
function markNames(root) {
  for (const w of root.querySelectorAll(".im > .who:not([data-wsx-name])")) {
    w.dataset.wsxName = "";
    const t = w.textContent.trim();
    if (t !== "Hexera" && t !== "You") w.classList.add("wsx-name-keep");
  }
}
function watchNames() {
  const list = document.getElementById("cc");
  if (!list) return false;
  const look = () => { markNames(list); hideProceed(list); };
  look();
  new MutationObserver(look).observe(list, { childList: true });
  return true;
}

/* ------------------------------------------------------------------ the live "About" line on a sent message */
/* a message goes with the chip's context: once its bubble is drawn, it carries the same line a reload shows */
function labelNext(ctx) {
  if (!ctx || !Object.keys(ctx).length) return;
  const before = document.querySelectorAll("#cc .im.user").length;
  let tries = 0;
  const look = () => {
    const users = document.querySelectorAll("#cc .im.user");
    if (users.length > before) { drawAbout(users[users.length - 1], ctx); return; }
    if (++tries < 20) requestAnimationFrame(look);
  };
  requestAnimationFrame(look);
}

/* ------------------------------------------------------------------ a study's Stop */
let _names = false;
function mount() {
  if (!_names) _names = watchNames();
  const ctl = mountControls({ chat, getContext, currentPart, stopStudy: workspaceApi.stopStudy, labelNext });
  if (!ctl) return false;
  onPush("study", (msg) => { if (msg && msg.study) ctl.setStudy(msg.study); });
  return true;
}
if (!mount()) {
  // the composer binds the chat a moment after the page's modules load
  let tries = 0;
  const again = () => { if (!mount() && ++tries < 40) setTimeout(again, 250); };
  setTimeout(again, 0);
}
