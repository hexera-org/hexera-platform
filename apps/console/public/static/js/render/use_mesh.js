// Responsibility: "Use this mesh": the one button beside the line that a mesh of a run is ready (the run box, a study's row).
//                 With two or more ready a small arrow opens the short list of them, the run's own best first.
// Boundaries: which meshes are ready, which is the best, their numbers and their words are the server's (application/take_mesh).
//             It draws nothing until one is there, asks nothing back and says nothing in the chat; who draws the line hears
//             through `said` that no build runs any more (one was taken, or Opus chose), and through `back` that the run goes on
//             after all. The API calls come in as `list` and `take`.
import { esc } from "../core/format.js";

const CHEVRON = `<svg viewBox="0 0 10 6" aria-hidden="true"><path d="M1 1l4 4 4-4" fill="none" stroke="currentColor"`
  + ` stroke-width="1.3"/></svg>`;
/** The line under the button when a press did not get through. */
export const TAKE_FAILED = "That did not reach the run. Try again.";
/** What a mesh misses is told by its first few; the rest is counted. */
const SHOWN = 2;
const AGAIN_MS = 3000, AGAIN_MAX_MS = 60000;

const numbers = (m) => [m.count, m.worst].filter(Boolean).join(" · ");

/** "Misses: holes at 2 mm (3.1 mm); and 2 more", or that nothing asked is missed. */
export function missWords(m) {
  const all = m.misses || [], more = all.length - SHOWN;
  if (!all.length) return m.meets_all ? "Meets everything you asked for" : "Nothing missed so far";
  return `Misses: ${all.slice(0, SHOWN).join("; ")}${more > 0 ? `; and ${more} more` : ""}`;
}

/** The button for one run. list() -> {meshes, over, says?} and take(build) -> the same, null when unread; said(words) when no
 *  build runs in it any more; back(line) when one does again, with the line that said so.
 *  -> {el, refresh(), late(line), close(), over}: refresh asks what is ready now, close takes the button away for good. A line that
 *  comes once it is over is one that was on its way, or the mesh they took failed the last check: `late` asks the run which. */
export function useMesh({ list, take, said = () => {}, back = () => {} }) {
  const el = document.createElement("span");
  el.className = "um";
  el.hidden = true;
  el.innerHTML = `<span class="um-b"><button type="button" class="um-use">Use this mesh</button>`
    + `<button type="button" class="um-more" aria-haspopup="menu" aria-expanded="false" aria-label="Choose another ready mesh"`
    + ` hidden>${CHEVRON}</button></span><span class="um-err" role="alert" hidden></span>`;
  const use = el.querySelector(".um-use"), more = el.querySelector(".um-more"), err = el.querySelector(".um-err");
  // THE LIST IS A POPOVER OF THE PAGE (as the part's own menu): the scrolling chat cannot cut it, a click beside it and
  // Escape close it, and the lines drawn again around the button leave it open
  const menu = document.createElement("div");
  menu.className = "um-menu";
  menu.setAttribute("role", "menu");
  menu.setAttribute("popover", "auto");
  more.popoverTargetElement = menu;
  let meshes = [], busy = false, over = false, closed = false, wait = AGAIN_MS, timer = 0, line = "";
  const open = () => menu.isConnected && menu.matches(":popover-open");
  const items = () => [...menu.querySelectorAll(".um-i")];

  function fill() {
    const at = document.activeElement && menu.contains(document.activeElement) ? document.activeElement.dataset.build : null;
    menu.innerHTML = meshes.map((m) => `<button type="button" role="menuitem" class="um-i" data-build="${esc(m.build)}">`
      + `<span class="um-n">${esc(m.name)}${m.best ? `<em>Best so far</em>` : ""}</span>`
      + `<span class="um-f">${esc(numbers(m))}</span><span class="um-m">${esc(missWords(m))}</span></button>`).join("");
    if (at !== null) (items().find((b) => b.dataset.build === at) || items()[0]).focus({ preventScroll: true });
  }
  /* under the button, or over its line where there is no room below; never off the page */
  function place() {
    if (!open()) return;
    const r = el.querySelector(".um-b").getBoundingClientRect(), w = menu.offsetWidth, h = menu.offsetHeight;
    const below = r.bottom + 6, above = Math.min(r.top, el.parentElement.getBoundingClientRect().top) - h - 6;
    menu.style.left = `${Math.round(Math.max(8, Math.min(r.right - w, innerWidth - w - 8)))}px`;
    menu.style.top = `${Math.round(below + h <= innerHeight - 8 ? below : Math.max(8, above))}px`;
  }
  function draw() {
    el.hidden = closed || over || !meshes.length;
    more.hidden = meshes.length < 2;
    if (meshes.length) use.title = [meshes[0].name, numbers(meshes[0])].filter(Boolean).join(": ");
    use.disabled = more.disabled = busy;
    if (el.hidden || more.hidden) { if (open()) menu.hidePopover(); if (el.hidden) menu.remove(); return; }
    if (!menu.isConnected) document.body.appendChild(menu);
    if (open()) { fill(); place(); }
  }
  function got(answer) {
    const late = line;
    line = "";
    meshes = (answer && answer.meshes) || [];
    if (answer && answer.over && (!over || late)) { over = true; said(String(answer.says || "")); }
    else if (answer && !answer.over && over) { over = false; back(late); }
    draw();
  }
  async function refresh() {
    clearTimeout(timer);
    if (closed || (over && !line)) return;
    const asked = line, answer = await list().catch(() => null);
    if (closed || busy || line !== asked || (over && !line)) return;
    if (answer) { wait = AGAIN_MS; got(answer); return; }
    // (not read just now: a ready mesh is not out of reach until the next build ends because one answer was lost)
    timer = setTimeout(refresh, wait);
    wait = Math.min(wait * 2, AGAIN_MAX_MS);
  }
  async function press(build) {
    if (busy || over || closed) return;
    busy = true;
    err.hidden = true;
    if (open()) menu.hidePopover();
    draw();
    const answer = await take(build).catch(() => null);
    busy = false;
    if (closed) return;
    if (!answer) { err.textContent = TAKE_FAILED; err.hidden = false; draw(); refresh(); return; }
    got(answer);
  }

  use.addEventListener("click", () => press(""));
  menu.addEventListener("click", (e) => { const b = e.target.closest(".um-i"); if (b) press(b.dataset.build); });
  menu.addEventListener("beforetoggle", (e) => {
    more.setAttribute("aria-expanded", String(e.newState === "open"));
    if (e.newState === "open") fill();
  });
  menu.addEventListener("toggle", (e) => {
    const on = e.newState === "open";
    // (it follows its button while the chat scrolls under it)
    for (const [at, what] of [[window, "resize"], [document, "scroll"]]) at[on ? "addEventListener" : "removeEventListener"](what, place, true);
    if (!on) return;
    place();
    if (items()[0]) items()[0].focus({ preventScroll: true });
    refresh();
  });
  menu.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const all = items(), i = all.indexOf(document.activeElement);
    const next = all[(i + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length];
    if (next) next.focus({ preventScroll: true });
  });
  return {
    el, refresh,
    late(words) { line = String(words || ""); wait = AGAIN_MS; refresh(); },
    close() { closed = true; clearTimeout(timer); draw(); },
    get over() { return over; },
  };
}
