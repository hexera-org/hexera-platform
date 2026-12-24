// Responsibility: Carry the owner's decision to stop a run - the confirm step, the reason, the call.
// Boundaries: it reports nothing back. The stream and the poller deliver a cancelled run's ending
//             exactly as they deliver every other, so cancelling renders through the one terminal path.

/* Stopping a run is the one thing on this page that cannot be undone from the page, so it is the
 * one thing the page asks about first. The modal is the same shape as the re-review dialogs in
 * viewer/dispute.js: a question, a reason box, a way out, and one primary action.
 */
import { cancelJob } from "../api/endpoints.js";

/** The runs that were stopped with a mesh ready and are handing it over (the API's `finishing`): stopping one again ends it
 *  at once, with no mesh. */
const finishing = new Set();

/** What the dialog says will happen: the server decides it, by whether a mesh of the run is ready (`ready`: the page shows
 *  that one is). */
export const stopWords = (again, ready = false) => again
  ? "The mesh that was ready is being handed over. Stop now, and you get no mesh from this run."
  : ready ? "The run ends now and cannot be resumed. A mesh of it is ready: you get that one."
  : "The run ends now and cannot be resumed. If one of its meshes is ready, you get that one. With none, the run is not charged.";

/** The dialog's line when the stop was refused. */
export const STOP_FAILED = "The run could not be stopped just now. Try again in a moment.";

function modal(html) {
  const m = document.createElement("div");
  m.className = "v-modal";
  m.innerHTML = html;
  document.body.appendChild(m);
  // Escape closes it, and focus lands inside, so a keyboard user is not stranded behind it.
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const close = () => { document.removeEventListener("keydown", onKey); m.remove(); };
  document.addEventListener("keydown", onKey);
  m.querySelector("textarea, button")?.focus();
  return { el: m, close };
}

/** Ask, then stop. When the API refuses (a run that already finished, a network failure) the dialog says so in a
 *  plain line and stays open, so the user can try again or keep the run. */
export function confirmCancel(jobId, ready = false) {
  if (!jobId) return;
  const again = finishing.has(jobId);
  const { el: m, close } = modal(`<div class="box"><h3>Stop this run?</h3>
    <div>${stopWords(again, ready)}</div>
    <textarea id="c-reason" maxlength="500" placeholder="Why are you stopping it? (optional - kept with the run)"></textarea>
    <div class="row2"><button class="v-btn" id="c-keep">Keep running</button>
    <button class="v-btn primary" id="c-go">Stop run</button></div></div>`);

  m.querySelector("#c-keep").onclick = close;
  const go = m.querySelector("#c-go");
  go.onclick = async () => {
    go.disabled = true;
    go.textContent = "Stopping…";
    try {
      const got = await cancelJob(jobId, m.querySelector("#c-reason").value || "", again);
      if (got && got.finishing) finishing.add(jobId);
      // Nothing to render here: the closing line arrives on the stream and the poller sees the
      // status, the same way a finished run reaches the page.
      close();
    } catch (e) {
      go.disabled = false;
      go.textContent = "Stop run";
      // said in plain words, in the dialog itself: never a browser alert, a raw error or the assistant speaking
      let err = m.querySelector(".v-acc-err");
      if (!err) { err = document.createElement("p"); err.className = "v-acc-err"; err.setAttribute("role", "alert"); m.querySelector(".row2").before(err); }
      err.textContent = STOP_FAILED;
    }
  };
}
