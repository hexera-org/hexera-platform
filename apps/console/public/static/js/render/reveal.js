// Responsibility: Type a checked reply out in the chat, word by word and quickly (Areen, 15 Dec: "feel like ChatGPT /
// Claude"), once the whole reply is ready; and pace a reply's text as it streams in (render/thinking.js).
// Boundaries: markup it is handed only - the reply's text is already rendered (core/format.mdChat); a reopened
// conversation and reduced motion show it whole. No timers outlive the element.

/* the whole reveal takes about this long, however long the reply: a normal reply ~1-2 s */
export const REVEAL_MS = 1400;
const MIN_STEP_MS = 8, MAX_STEP_MS = 45;

function calm() {
  return !!(globalThis.matchMedia && globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

/* wrap every word of `el`'s text in a hidden span, leaving the markup (lists, tables, bold) as it is */
function wrapWords(el) {
  const words = [];
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walk.nextNode()) nodes.push(walk.currentNode);
  for (const node of nodes) {
    const parts = node.nodeValue.split(/(\s+)/);
    if (parts.length < 2 && !parts[0]) continue;
    const frag = document.createDocumentFragment();
    for (const p of parts) {
      if (!p) continue;
      if (/^\s+$/.test(p)) { frag.appendChild(document.createTextNode(p)); continue; }
      const s = document.createElement("span");
      s.className = "rw";
      s.textContent = p;
      frag.appendChild(s);
      words.push(s);
    }
    node.parentNode.replaceChild(frag, node);
  }
  return words;
}

/** Type out the reply in `el` (its markup already in place). Resolves when every word shows; the element ends with
 *  exactly the markup it started with. `total`: the reveal's length in ms. */
export function typeOut(el, total = REVEAL_MS) {
  if (!el || calm()) return Promise.resolve();
  const whole = el.innerHTML;
  const words = wrapWords(el);
  if (words.length < 2) { el.innerHTML = whole; return Promise.resolve(); }
  el.classList.add("typing");
  const step = Math.max(MIN_STEP_MS, Math.min(MAX_STEP_MS, total / words.length));
  const per = Math.max(1, Math.round(words.length / Math.max(1, total / step)));
  let i = 0;
  return new Promise((done) => {
    const finish = () => { el.classList.remove("typing"); el.innerHTML = whole; done(); };
    const tick = () => {
      if (!el.isConnected) { done(); return; }
      for (let k = 0; k < per && i < words.length; k++) words[i++].classList.add("on");
      if (i >= words.length) { finish(); return; }
      setTimeout(tick, step);
    };
    tick();
  });
}

/* ------------------------------------------------------------------ text as it streams (render/thinking.js) */
/* the pace: `base` characters a second at least; a backlog is shown within `lag` seconds; the speed eases toward its
   target at `ease` a second (no lurches); a checked reply that lands while some of it is still to show finishes within
   `settle` seconds */
export const PACE = { base: 70, lag: 0.6, ease: 6, settle: 0.5 };

/** how many characters of text `html` holds */
export function textLength(html) {
  const t = document.createElement("template");
  t.innerHTML = html || "";
  return t.content.textContent.length;
}

/** the first `n` characters of `html`'s text, with the markup around them kept (a list stays a list, bold stays
 *  bold); everything after them is left out. No element is left open without text in it. */
export function cutHtml(html, n) {
  const t = document.createElement("template");
  t.innerHTML = html || "";
  const root = t.content;
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let left = Math.max(0, Math.floor(n)), last = null;
  while (walk.nextNode()) {
    const node = walk.currentNode, len = node.nodeValue.length;
    if (left >= len) { left -= len; last = node; if (!left) break; continue; }
    if (left > 0) { node.nodeValue = node.nodeValue.slice(0, left); last = node; }
    break;
  }
  if (!last) return "";
  if (root.lastChild) {
    const r = document.createRange();
    r.setStartAfter(last);
    r.setEndAfter(root.lastChild);
    r.deleteContents();
  }
  const out = document.createElement("div");
  out.appendChild(root);
  return out.innerHTML;
}

/** One step of the reveal: `shown` characters of `total` after `dt` seconds at speed `rate`; returns {shown, rate}. */
export function pace(shown, total, rate, dt, p = PACE) {
  const backlog = Math.max(0, total - shown);
  if (!backlog) return { shown: total, rate: Math.min(rate, p.base) };
  const target = Math.max(p.base, backlog / p.lag);
  const r = rate + (target - rate) * Math.min(1, dt * p.ease);
  // eased, but never slower than the floor, and never so slow that the backlog outlasts about a second
  const speed = Math.max(r, p.base, backlog / (p.lag + 0.4));
  return { shown: Math.min(total, shown + speed * dt), rate: speed };
}
