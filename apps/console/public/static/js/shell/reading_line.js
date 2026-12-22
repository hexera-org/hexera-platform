// Responsibility: THE PART READ'S PROGRESS ABOVE THE CHAT BOX (Areen, 21 Dec): while the geometry check reads the
//                 part, one quiet line just above the message box - "Reading your part · measuring the shape · 6 min" -
//                 in the turn's own "Working… 35 s" look (css/chat.css .ag-steps); gone once the read is done. It is
//                 not a chat message: it lives in #input-bar, never in the conversation.
// Boundaries: words only from the check's progress view (application/geometry_progress: `live`, `current`, the steps'
//             seconds, `slow`, `stops_in_s`, `note`); a field it does not have is not said - no estimate is made here.
//             shell/composer.js's check watch and card read feed it, and it does what its Stop asks (Areen, 22 Dec: a
//             reading that takes too long or is broken can be quit).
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

/* what the line is drawn from: the check's progress, the part's reading (GET /chat/card), and what a Stop said */
let _check = null, _part = null, _sid = "", _said = "", _stopping = false;

/** The line's words now: the check's own step while it is at work, else that the part is still on its way or being read. */
function wordsNow() {
  const w = readingWords(_check);
  if (w || !_part || _part.state !== "running") return w;
  if (_part.uploading) return "Uploading your part";
  const s = Number(_part.seconds);
  return s >= 1 ? `Reading your part · ${durationWords(s)}` : "Reading your part";
}

/** Show (or update, or take away) the line for `sessionId`'s check progress `p`. */
export function showReading(p, sessionId) {
  if (!p && sessionId && _sid && _sid !== String(sessionId)) return;
  _check = p; if (sessionId) _sid = String(sessionId);
  draw();
}

/** How the part's reading goes (`part_reading`; `uploading` while the file is still on its way), null for none. It keeps
 *  the line, and its Stop, when the check has nothing to say: a reading that hangs can always be left. */
export function showPart(reading) { _part = reading || null; draw(); }

let _onStop = async () => {};
/** What Stop does: a function that rejects with the plain line when it could not. */
export function onStopReading(fn) { _onStop = fn; }

async function stop() {
  if (_stopping) return;
  _stopping = true; _said = ""; draw();
  try { await _onStop(); } catch (e) { _said = String((e && e.message) || "") || "It could not be stopped just now. Press Stop again."; }
  _stopping = false; draw();
}

function draw() {
  const bar = document.getElementById("input-bar"), inner = document.getElementById("input-inner");
  let el = document.getElementById(ID);
  const now = wordsNow();
  if (!now) { _said = ""; if (el) el.remove(); return; }
  if (!bar || !inner) return;
  if (!el) {
    el = document.createElement("div");
    el.id = ID; el.className = "ag-steps box-reading";
    el.innerHTML = '<span class="br-words" role="status"></span><button type="button" class="br-stop" aria-label="Stop reading this part">Stop</button>';
    el.querySelector(".br-stop").addEventListener("click", stop);
    bar.insertBefore(el, inner);
  }
  el.dataset.session = _sid;
  const words = _stopping ? "Stopping…" : _said || now;
  // (one line: what does not fit is in its title, with the check's own slow note)
  const title = [words, String((_check && _check.note) || "")].filter(Boolean).join("\n");
  const w = el.querySelector(".br-words"), b = el.querySelector(".br-stop");
  if (w.title !== title) w.title = title;
  if (w.textContent !== words) w.textContent = words;
  if (b.disabled !== _stopping) b.disabled = _stopping;
}
