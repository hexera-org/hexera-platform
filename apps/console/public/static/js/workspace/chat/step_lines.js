// Responsibility: The steps an Opus reply keeps (spec F2, contract 8.8), as the ONE group the live turn showed
// (render/thinking.js): folded, under "Thought for 12 s" (or "4 steps"), opening on a click. The question card (the
// question, and "You answered: …" under it), and the "About #14" line on the message a context went with.
// Boundaries: markup only, from the stored message; the words are the server's.

import { esc } from "../../core/format.js";
import { groupHtml, thoughtWords } from "../../render/thinking.js";
import { buildName } from "../builds/picker.js";

/** the steps group, folded ("" when there are none); `seconds`: how long Opus thought, when known */
export function stepsHtml(steps, seconds = null) {
  const list = (Array.isArray(steps) ? steps : []).map((s) => String(s || "").trim()).filter(Boolean);
  if (!list.length) return "";
  return groupHtml(list, thoughtWords(seconds, list.length), false);
}

/* the steps into an Opus message's element, once, above its words */
export function drawSteps(el, steps, seconds = null) {
  if (!el || el.querySelector(":scope > .ag-steps")) return null;
  const html = stepsHtml(steps, seconds);
  if (!html) return null;
  const txt = el.querySelector(":scope > .txt");
  if (txt) txt.insertAdjacentHTML("beforebegin", html);
  else el.insertAdjacentHTML("beforeend", html);
  return el.querySelector(":scope > .ag-steps");
}

/* the question card: the question in bold, the user's answer under it ("You answered: Best shape") */
export function answeredHtml(answer, question = "") {
  const a = String(answer ?? "").trim();
  if (!a) return "";
  const q = String(question ?? "").trim();
  return `<div class="wsx-asked">${q ? `<div class="wsx-q">${esc(q)}</div>` : ""}`
    + `<div class="wsx-answered">You answered: <span class="wsx-answer">${esc(a)}</span></div></div>`;
}

/* "About Build 3 · Volume & layers · growth": what a message was about, in words (no ids: a version or a study is named
   by what it is) */
export function aboutWords(ctx) {
  if (!ctx || typeof ctx !== "object") return "";
  const bits = [];
  if (Number.isInteger(ctx.build)) bits.push(buildName(ctx.build));
  if (ctx.step) bits.push(String(ctx.step));
  if (ctx.input) bits.push(String(ctx.input));
  if (!bits.length && ctx.version) bits.push("the version");
  if (!bits.length && ctx.study) bits.push("the study");
  return bits.length ? `About ${bits.join(" · ")}` : "";
}

export function aboutHtml(ctx) {
  const w = aboutWords(ctx);
  return w ? `<div class="wsx-about" title="${esc(w)}">${esc(w)}</div>` : "";
}
