// Responsibility: Draw one Opus turn in the conversation the way Claude.ai draws one: a still mark while Opus works and
// has written nothing yet, ONE collapsible group of its steps ("Working… 8 s" open, "Thought for 12 s" folded once the
// answer starts), and its words as they stream in; and the small "Stopped" mark a stopped reply keeps.
// Boundaries: markup and the turn's own clock only; it knows nothing of sockets, polls or keys (shell/composer.js feeds
// it) and never decides what is said: the checked reply always takes the turn's place (settleInto). The mark has no
// words and does not move; css/chat.css draws it.

import { esc, mdChat } from "../core/format.js";
import { prettyText } from "../core/engineering_text.js";
import { PACE, cutHtml, pace, textLength } from "./reveal.js";
import { get as getState } from "../core/state.js";

const HEX = "9,1.5 15.5,5.25 15.5,12.75 9,16.5 2.5,12.75 2.5,5.25";

/** The small hexagon mark alone (also the live card's "Reading your part…"). */
export function workingMark() {
  return `<svg class="tk-mark" viewBox="0 0 18 18" aria-hidden="true" focusable="false"><polygon points="${HEX}"/></svg>`;
}

/** THE ONE THINKING MARK: still, no words; a screen reader hears one steady label - Opus's only on a part Opus owns
 *  (a kept route's reply is Hexera's, as the box's prompt says: composer messagePrompt). */
export function markHtml() {
  return `<span class="tk" role="status" aria-label="${getState.opus() ? "Opus" : "Hexera"} is working">${workingMark()}</span>`;
}

/** a turn with no step yet shows its clock in the group from this many seconds on */
export const GROUP_AFTER_S = 5;
/** the one plain line of a retried model call, when the push carries none (contracts/chat_push `retrying`) */
export const RETRY_WORDS = "Opus couldn't answer, trying again…";

export const workingWords = (s) => `Working… ${Math.max(0, Math.floor(s))} s`;
/** the folded group's summary: how long Opus thought, else how many steps */
export function thoughtWords(seconds, steps = 0) {
  const s = Number(seconds);
  if (Number.isFinite(s) && s >= 1) return `Thought for ${Math.round(s)} s`;
  if (steps) return `${steps} step${steps === 1 ? "" : "s"}`;
  return "Thought for a moment";
}

const lineHtml = (t) => `<div class="ag-line">${esc(t)}</div>`;

/** THE STEPS GROUP as markup (a <details>): `open` while Opus works. The same group a reply keeps on a reload
 *  (workspace/chat/step_lines.js). */
export function groupHtml(lines, summary, open = false) {
  return `<details class="ag-steps wsx-steps"${open ? " open" : ""}><summary>${esc(summary)}</summary>`
    + `<div class="ag-lines">${(lines || []).map(lineHtml).join("")}</div></details>`;
}

/** The small mark a stopped reply keeps under what it had written. */
export const STOPPED_HTML = '<div class="ag-stopped">Stopped</div>';

const calm = () => Boolean(globalThis.matchMedia && globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches);
const now = () => (globalThis.performance ? performance.now() : Date.now());
const frame = (fn) => (globalThis.requestAnimationFrame ? requestAnimationFrame(fn) : setTimeout(() => fn(now()), 16));

/** ONE TURN in `el` (its place in the conversation, render/stage.pending). Queued: nothing shows. Working: the mark (if
 *  the composer gives it the mark), the group once there is a step or GROUP_AFTER_S has passed, then the words. */
export function createTurn(el) {
  const st = { mode: "queued", t0: 0, markOn: false, lines: [], live: [], html: "", total: 0, shown: 0, rate: 0,
    cut: -1, last: 0, thought: null, timer: null, flowing: false, folded: false, ended: false };
  el.classList.add("im", "assistant", "im-pending", "ag-turn");
  el.innerHTML = "";
  const part = (cls) => el.querySelector(`:scope > .${cls}`);
  const elapsed = () => (st.t0 ? (now() - st.t0) / 1000 : 0);
  const allLines = () => [...st.lines];

  function drawMark() {
    const want = st.mode === "working" && st.markOn && !st.html && !st.ended;
    const has = part("tk");
    if (want && !has) el.insertAdjacentHTML("afterbegin", markHtml());
    if (!want && has) has.remove();
  }
  function drawGroup() {
    const lines = allLines();
    let g = part("ag-steps");
    const want = st.mode === "working" && (lines.length || elapsed() >= GROUP_AFTER_S || st.html);
    if (!want) { if (g) g.remove(); return; }
    if (!lines.length && st.html) { if (g) g.remove(); return; }     // answered at once: no empty group
    if (!g) {
      const t = document.createElement("template");
      t.innerHTML = groupHtml([], "", true);
      g = t.content.firstElementChild;
      const txt = part("ag-text");
      if (txt) txt.before(g); else el.appendChild(g);
    }
    const box = g.querySelector(".ag-lines");
    const have = box.children.length;
    for (const l of lines.slice(have)) box.insertAdjacentHTML("beforeend", lineHtml(l));
    // the answer started: the group folds under how long Opus thought (a click opens it again)
    if (st.html && !st.folded) { st.folded = true; g.open = false; }
    g.querySelector("summary").textContent = st.html ? thoughtWords(st.thought ?? elapsed(), lines.length) : workingWords(elapsed());
  }
  function drawText(dt) {
    if (!st.html) return;
    let txt = part("ag-text");
    if (!txt) { txt = document.createElement("div"); txt.className = "txt md ag-text"; el.appendChild(txt); }
    const next = calm() ? { shown: st.total, rate: st.rate } : pace(st.shown, st.total, st.rate, dt);
    st.shown = next.shown; st.rate = next.rate;
    const n = Math.floor(st.shown);
    if (n !== st.cut) { st.cut = n; txt.innerHTML = n >= st.total ? st.html : cutHtml(st.html, n); }
  }
  function draw() { drawMark(); drawGroup(); drawText(0); el.classList.toggle("ag-queued", st.mode === "queued"); }
  function flow() {
    if (st.flowing) return;
    st.flowing = true; st.last = now();
    const tick = (t) => {
      if (!el.isConnected || st.ended) { st.flowing = false; return; }
      const dt = Math.min(0.1, Math.max(0, (t - st.last) / 1000)); st.last = t;
      drawText(dt);
      if (st.shown < st.total) frame(tick); else st.flowing = false;
    };
    frame(tick);
  }
  function clock() {
    if (st.timer) return;
    st.timer = setInterval(() => {
      if (!el.isConnected || st.ended) { clearInterval(st.timer); st.timer = null; return; }
      if (!st.html) drawGroup();
    }, 1000);
  }
  const add = (line) => {
    const t = String(line || "").trim();
    if (t && !st.lines.includes(t)) { st.lines.push(t); return true; }
    return false;
  };

  return {
    el,
    get mode() { return st.mode; },
    queue() { if (st.mode === "queued") draw(); },
    /** Opus started on it (its first push, or the send when nothing else is going) */
    start() {
      if (st.mode === "working" || st.ended) return;
      st.mode = "working"; st.t0 = now(); draw(); clock();
    },
    /** the composer's one-mark rule: whether this turn shows the mark */
    mark(on) { if (st.markOn !== !!on) { st.markOn = !!on; drawMark(); } },
    /** a step ("Measured the holes") or the retry's one line */
    line(words) { this.start(); if (add(words)) drawGroup(); },
    /** a live push: the turn's thinking lines so far and its words so far */
    live(d) {
      this.start();
      let grew = false;
      for (const l of Array.isArray(d && d.lines) ? d.lines : []) grew = add(l) || grew;
      if (d && typeof d.thought_s === "number") st.thought = d.thought_s;
      if (d && d.text) {
        const html = mdChat(prettyText(String(d.text)));
        if (html !== st.html) { st.html = html; st.total = textLength(html); st.cut = -1; }
        drawMark(); drawGroup(); flow();
      } else if (grew) drawGroup();
    },
    hasText() { return !!st.html; },
    lines: allLines,
    seconds() { return st.thought ?? (st.t0 ? Math.round(elapsed()) : null); },
    /** the checked reply has come: it takes this place, finishing the words from where they had got to */
    settleInto(bubble) {
      st.ended = true;
      const txt = bubble && bubble.querySelector(":scope > .txt");
      if (txt && st.html && !calm()) {
        const whole = txt.innerHTML, total = textLength(whole);
        let shown = Math.min(st.shown, total);
        if (shown < total) {
          const rate = Math.max(st.rate, PACE.base, (total - shown) / PACE.settle);
          txt.innerHTML = cutHtml(whole, shown);
          let last = now();
          const tick = (t) => {
            if (!txt.isConnected) return;
            shown = Math.min(total, shown + rate * Math.min(0.1, Math.max(0, (t - last) / 1000))); last = t;
            if (shown >= total) { txt.innerHTML = whole; return; }
            txt.innerHTML = cutHtml(whole, shown);
            frame(tick);
          };
          frame(tick);
        }
      }
      if (el.isConnected && bubble) el.replaceWith(bubble); else el.remove();
    },
    end() { st.ended = true; el.remove(); },
  };
}
