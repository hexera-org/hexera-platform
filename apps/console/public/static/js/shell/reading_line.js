// Responsibility: THE PART READ'S PROGRESS ABOVE THE CHAT BOX (Areen, 21 Dec): while the geometry check reads the
//                 part, one quiet line just above the message box - "Reading your part · measuring the shape · 6 min" -
//                 in the turn's own "Working… 35 s" look (css/chat.css .ag-steps); gone once the read is done. It is
//                 not a chat message: it lives in #input-bar, never in the conversation.
// Boundaries: words only from the check's progress view (application/geometry_progress: `live`, `current`, the steps'
//             seconds, `slow`, `stops_in_s`, `note`); a field it does not have is not said - no estimate is made here.
//             shell/composer.js's check watch feeds it.
import { esc } from "../core/format.js";

const ID = "box-reading";

/** A duration as the Working line says it: "35 s", "6 min". */
export function durationWords(s) {
  const v = Math.max(0, Math.floor(Number(s) || 0));
  return v < 60 ? `${v} s` : `${Math.floor(v / 60)} min`;
}

/** The read's time so far: its steps' own seconds (the queue's wait left out), else the step's; null unknown. */
function elapsed(p) {
  const steps = Array.isArray(p.steps) ? p.steps.filter((s) => s && s.key !== "queued" && s.seconds != null) : [];
  if (steps.length) return steps.reduce((t, s) => t + Number(s.seconds || 0), 0);
  return p.elapsed_s != null ? Number(p.elapsed_s) : null;
}

/** The line's words for a progress view, "" when the part is not being read. Pure. */
export function readingWords(p) {
  if (!p || !p.live || !["queued", "running"].includes(p.state)) return "";
  const step = String(p.current || "").trim().replace(/[….]+$/, "");
  const bits = ["Reading your part"];
  if (step) bits.push(step.charAt(0).toLowerCase() + step.slice(1));
  const t = elapsed(p);
  if (t != null && Number.isFinite(t)) bits.push(durationWords(t));
  if (p.slow === "very" && p.stops_in_s != null) bits.push(`stops itself within ${Math.floor(Number(p.stops_in_s) / 60) + 1} min`);
  else if (p.slow) bits.push("slower than usual");
  return bits.join(" · ");
}

/** Show (or update, or take away) the line for `sessionId`'s check progress `p`. */
export function showReading(p, sessionId) {
  const bar = document.getElementById("input-bar"), inner = document.getElementById("input-inner");
  let el = document.getElementById(ID);
  const words = readingWords(p);
  if (!words) { if (el && (!sessionId || el.dataset.session === String(sessionId))) el.remove(); return; }
  if (!bar || !inner) return;
  if (!el) {
    el = document.createElement("div");
    el.id = ID; el.className = "ag-steps box-reading"; el.setAttribute("role", "status");
    bar.insertBefore(el, inner);
  }
  el.dataset.session = String(sessionId || "");
  // (one line: what does not fit is in its title, with the check's own slow note)
  const title = [words, String((p && p.note) || "")].filter(Boolean).join("\n");
  if (el.title !== title) el.title = title;
  const html = esc(words);
  if (el.innerHTML !== html) el.innerHTML = html;
}
