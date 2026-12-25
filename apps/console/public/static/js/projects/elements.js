// Responsibility: THE PROJECTS LISTS (Areen, 19 Dec): <hexera-projects> - the Projects page: one row per project
//                 (a part's conversation), as many as the window shows and the next ones on the way down, a search as
//                 you type over all of them, and on each row a small menu of the runs made inside it - and
//                 <hexera-recent>, the sidebar's newest projects. A row opens the project's chat with everything in
//                 it; a run in the menu opens the chat at that run.
// Boundaries: plain DOM in the element's own light DOM, so the console's sheets style it and the page tests drive it
//             on ?mock=1. Data from projects/data.js; words from the server's rows (tone, status_words, verdict,
//             kind_words) and ageWords. The console hosts the elements (runs/page.tsx, sidebar.tsx); the link base
//             comes from their `runs-href` attribute.
import { esc } from "../core/format.js";
import { busy } from "../core/press.js";
import { CHANGED, known, older, read, search, subscribe } from "./data.js";

/** How often the sidebar reads again while the tab is visible (a run the workbench starts shows up). */
export const RECENT_POLL_MS = 20000;
/** The pause in typing after which the older projects, which are not on the page, are searched too. */
const TYPED_MS = 200;
/** Rows beyond the ones the window shows, so that the list can be scrolled. */
const SPARE = 2;

/** How long ago something happened, in the shortest honest words ("now", "12 min ago", "3 h ago", "2 d ago",
 *  "5 w ago"); "" when the time is missing or more than a minute in the future. The console's recent-runs.ts rule. */
export function ageWords(iso, now = Date.now()) {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then) || !Number.isFinite(now)) return "";
  const s = (now - then) / 1000;
  if (s < -60) return "";
  if (s < 60) return "now";
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} h ago`;
  const d = Math.floor(h / 24);
  return d < 14 ? `${d} d ago` : `${Math.floor(d / 7)} w ago`;
}

/* the tones the server gives a run or a project (application/projects.py mark): a mesh delivered, none made, running;
   any other is grey */
const MARK = { ok: "status--ok", bad: "status--fail", live: "status--run" };
const DOT = { ok: "ok", bad: "bad", live: "live" };

/** Where a project opens: its newest run's page (the chat with everything), else its conversation. */
export function projectHref(p, base = "/runs") {
  if (p.latest_run_id) return `${base}/${encodeURIComponent(p.latest_run_id)}`;
  if (p.session_id) return `${base}/new?session=${encodeURIComponent(p.session_id)}`;
  return `${base}/new`;
}

/** A run's name in its project's menu: its build as the build picker names it ("Build 3": the server's build_name),
 *  else its place in the project. The ledger number ("#n") is never said. */
export function runName(run, place) {
  return run.build_name ? String(run.build_name) : run.is_rerun ? `Re-review ${place}` : `Run ${place}`;
}

/** The words a search is matched against: the project's title, its file and the kind of mesh. */
function haystack(p) {
  return [p.title, p.file, p.kind_words].filter(Boolean).join(" ").toLowerCase();
}

/** Every word of the query is somewhere in the project's words. */
export function matches(p, query) {
  const words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const hay = haystack(p);
  return words.every((w) => hay.includes(w));
}

/* ------------------------------------------------------------------ the runs menu (one per page, in the top layer) */

let menu = null;
function runsMenu() {
  if (menu && menu.isConnected) return menu;
  menu = document.createElement("div");
  menu.className = "pj-menu";
  menu.setAttribute("role", "menu");
  menu.setAttribute("popover", "auto");
  menu.addEventListener("toggle", (e) => {
    if (e.newState !== "closed") return;
    const b = menu.__for;
    if (b) b.setAttribute("aria-expanded", "false");
  });
  document.body.append(menu);
  return menu;
}

function openRuns(button, p, base) {
  const m = runsMenu();
  if (m.matches(":popover-open") && m.__for === button) { m.hidePopover(); return; }
  if (m.matches(":popover-open")) m.hidePopover();
  const n = p.runs.length;
  m.innerHTML = `<p class="pj-menu-head">Runs in ${esc(p.title)}</p>` + p.runs.map((r, i) =>
    `<a role="menuitem" class="pj-menu-run" href="${esc(`${base}/${encodeURIComponent(r.id)}`)}" title="${esc(r.verdict)}">`
    + `<span class="sidebar__dot${DOT[r.tone] ? ` sidebar__dot--${DOT[r.tone]}` : ""}" aria-hidden="true"></span>`
    + `<span class="pj-menu-name">${esc(runName(r, n - i))}</span>`
    + `<span class="pj-menu-what">${esc(r.status_words)}${r.kind_words ? ` · ${esc(r.kind_words)}` : ""}</span>`
    + `<span class="pj-menu-age">${esc(ageWords(r.created_at))}</span></a>`).join("");
  m.__for = button;
  m.showPopover();
  button.setAttribute("aria-expanded", "true");
  place(m, button);
  const first = m.querySelector("a");
  if (first) first.focus({ preventScroll: true });
}

/** Under the button, kept on screen. */
function place(m, button) {
  const r = button.getBoundingClientRect(), w = m.offsetWidth, h = m.offsetHeight;
  const left = Math.max(8, Math.min(r.right - w, innerWidth - w - 8));
  const below = r.bottom + 6 + h <= innerHeight - 8;
  m.style.left = `${Math.round(left)}px`;
  m.style.top = `${Math.round(below ? r.bottom + 6 : Math.max(8, r.top - 6 - h))}px`;
}

/* ------------------------------------------------------------------ <hexera-projects>: the Projects page */

const again = (what) => ` <button type="button" class="pj-again">${what}</button>`;

function rowOf(p, base, now) {
  const kind = p.kind_words ? `<span class="run-kind">${esc(p.kind_words)}</span>` : "";
  const runs = p.run_count
    ? `<button type="button" class="pj-runs" aria-haspopup="menu" aria-expanded="false" `
      + `aria-label="${esc(`${p.run_count} ${p.run_count === 1 ? "run" : "runs"} in ${p.title}`)}">`
      + `${p.run_count}<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 4.5l3 3 3-3"/></svg></button>`
    : `<span class="cell-faint">—</span>`;
  return `<tr data-id="${esc(p.id)}">`
    + `<td class="col-main"><a class="row-link" href="${esc(projectHref(p, base))}">${esc(p.title)}</a>${kind}</td>`
    + `<td><span class="status ${MARK[p.tone] || ""}" title="${esc(p.verdict)}">${esc(p.status_words)}</span></td>`
    + `<td class="col-when">${esc(ageWords(p.updated_at, now))}</td>`
    + `<td class="col-num pj-col-runs">${runs}</td></tr>`;
}

/** A row that cannot be drawn says so in its place and costs no other row. */
function rowOrWhy(p, base, now) {
  try { return rowOf(p, base, now); } catch (e) {
    console.error("a project was not drawn", e);
    return `<tr class="pj-row-lost"><td class="col-main" colspan="4"><span class="cell-faint">This project can't be shown.</span></td></tr>`;
  }
}

class ProjectsList extends HTMLElement {
  connectedCallback() {
    if (this.__on) return;
    this.__on = true;
    this.innerHTML = `
      <div class="pj-bar"><input type="search" class="pj-search" placeholder="Search by part or project name"
        aria-label="Search by part or project name" autocomplete="off" spellcheck="false"></div>
      <div class="pj-state" role="status" aria-live="polite"></div>
      <section class="panel pj-panel" hidden>
        <table class="table table--rows pj-table">
          <thead><tr><th class="col-main">Project</th><th class="col-status">Status</th>
            <th class="col-when">Last run</th><th class="col-num pj-col-runs">Runs</th></tr></thead>
          <tbody></tbody>
        </table>
        <p class="pj-none" hidden></p>
      </section>
      <p class="pj-more" role="status" hidden></p>`;
    this.search = this.querySelector(".pj-search");
    this.search.addEventListener("input", () => this.typed());
    this.querySelector("tbody").addEventListener("click", (e) => {
      const b = e.target.closest(".pj-runs");
      if (!b) return;
      e.preventDefault();
      e.stopPropagation();
      const p = this.byId.get(b.closest("tr").dataset.id);
      if (p) openRuns(b, p, this.base());
    });
    this.byId = new Map();
    this.found = null;                               // what a search found among all projects: {items, more, next}
    this.busy = "";                                  // what the list waits for: "search", "older", or nothing
    this.missed = "";                                // the one of them that got no answer
    this.rows = this.measure();
    this.off = subscribe((d, news) => this.hear(d, news), () => this.rows);
    this.onScroll = () => this.fill(innerHeight / 2);
    this.onSize = () => { this.rows = this.measure(); this.fill(); };
    document.addEventListener("scroll", this.onScroll, { capture: true, passive: true });
    globalThis.addEventListener("resize", this.onSize);
    if (!known()) this.load();
  }

  disconnectedCallback() {
    if (this.off) this.off();
    if (this.asked) this.asked.abort();
    clearTimeout(this.soon);
    document.removeEventListener("scroll", this.onScroll, { capture: true });
    globalThis.removeEventListener("resize", this.onSize);
    this.__on = false;
  }

  base() { return this.getAttribute("runs-href") || "/runs"; }

  /** How many rows fill the window from where the list begins, and SPARE more: measured on a row as it is drawn. */
  measure() {
    const panel = this.querySelector(".pj-panel"), body = this.querySelector("tbody"), empty = !body.firstElementChild;
    if (empty) {
      body.innerHTML = rowOf({ title: "x", kind_words: "x", run_count: 1 }, "", 0);
      panel.hidden = false;
    }
    const row = body.firstElementChild, high = row.offsetHeight;
    let top = row.getBoundingClientRect().top;
    for (let a = this.parentElement; a; a = a.parentElement) top += a.scrollTop;
    if (empty) { body.innerHTML = ""; panel.hidden = true; }
    return Math.max(1, high ? Math.ceil((innerHeight - top) / high) : 1) + SPARE;
  }

  /** The list's one notice (dashboard.css .dashboard-notice, the console's own): waking, failed, empty or none. */
  state(kind) {
    const s = this.querySelector(".pj-state");
    s.dataset.state = kind;
    const notice = (tone, title, body, actions = "") =>
      `<section class="dashboard-notice dashboard-notice--${tone}"><div><h2>${title}</h2><p>${body}</p></div>`
      + (actions ? `<div class="dashboard-notice__actions">${actions}</div>` : "") + `</section>`;
    if (kind === "loading") {
      s.innerHTML = notice("loading", "Loading your projects…", "This can take a few seconds when Hexera has been quiet.");
    } else if (kind === "waiting") {
      s.innerHTML = notice("loading", "Loading your projects…", "No answer yet. We are asking again.");
    } else if (kind === "failed") {
      s.innerHTML = notice("error", "We couldn't load your projects", "Your projects are safe. Try again in a moment.",
        `<button type="button" class="btn pj-retry">Try again</button>`);
      const b = s.querySelector(".pj-retry");
      b.addEventListener("click", () => busy(b, () => this.load({ quiet: true })));
    } else if (kind === "empty") {
      s.innerHTML = notice("empty", "No projects yet", "Upload a geometry file and describe what the mesh is for.",
        `<a class="btn" href="${esc(`${this.base()}/new`)}">Start a project</a>`);
    } else s.innerHTML = "";
  }

  async load({ quiet = false } = {}) {
    if (!quiet) this.state("loading");
    if (!await read() && !known()) this.state("failed");
  }

  hear(d, { same = false, waiting = false } = {}) {
    if (!d && waiting) this.state("waiting");
    if (!d || waiting) return;
    if (same && !this.querySelector(".pj-panel").hidden) this.ages(); else this.draw();
  }

  ages() {
    const now = Date.now();
    for (const tr of this.querySelectorAll("tbody > tr[data-id]")) {
      const p = this.byId.get(tr.dataset.id);
      if (p) tr.querySelector(".col-when").textContent = ageWords(p.updated_at, now);
    }
  }

  /** The words typed: the loaded projects that match stand at once, the ones not loaded follow (look). */
  typed() {
    if (this.asked) this.asked.abort();
    clearTimeout(this.soon);
    this.found = null;
    this.busy = this.missed = "";
    const q = this.search.value.trim(), all = known();
    if (q && all && all.next) {
      this.busy = "search";
      this.soon = setTimeout(() => this.look(q), TYPED_MS);
    }
    this.draw();
  }

  /** Search all of the user's projects; `before` goes on after the last one found. True when it was answered. */
  async look(q, before = "") {
    const asked = this.asked = new AbortController();
    this.busy = "search";
    this.missed = "";
    this.note();
    const got = await search(q, { rows: this.rows, before, signal: asked.signal });
    if (asked.signal.aborted) return;
    this.busy = "";
    if (got) this.found = before ? { ...got, items: [...this.found.items, ...got.items] } : got;
    else this.missed = "search";
    this.draw();
  }

  /** The next screenful, when the list ends inside the window or less than `near` below it. */
  async fill(near = 0) {
    const d = this.found || (this.search.value.trim() ? null : known());
    if (this.busy || !d || !d.next || !this.offsetHeight || this.getBoundingClientRect().bottom > innerHeight + near) return;
    if (this.found) { await this.look(this.search.value.trim(), d.next); return; }
    this.busy = "older";
    this.missed = "";
    this.note();
    const got = await older(this.rows);
    if (this.busy === "older") this.busy = "";       // (a search begun meanwhile has its own)
    if (!got) this.missed = "older";
    this.note();
    if (got) this.fill();
  }

  draw() {
    try { this.paint(); } catch (e) {
      console.error("the projects were not drawn", e);
      this.querySelector(".pj-panel").hidden = this.querySelector(".pj-more").hidden = true;
      this.state("failed");
      return;
    }
    if (!this.missed) this.fill();
  }

  paint() {
    const all = known(), q = this.search.value.trim(), now = Date.now(), base = this.base();
    if (!all) return;
    // (a row the search found stands as it was last read, when it is among the loaded ones too)
    const fresh = new Map(all.items.filter(Boolean).map((p) => [p.id, p]));
    const items = this.found ? this.found.items.map((p) => (p && fresh.get(p.id)) || p)
      : q ? all.items.filter((p) => p && matches(p, q)) : all.items;
    this.byId = new Map(items.filter(Boolean).map((p) => [p.id, p]));
    this.querySelector("tbody").innerHTML = items.map((p) => rowOrWhy(p, base, now)).join("");
    this.state(all.items.length ? "" : "empty");
    this.querySelector(".pj-panel").hidden = !all.items.length;
    this.search.closest(".pj-bar").hidden = !all.items.length;
    const none = this.querySelector(".pj-none");
    none.hidden = items.length > 0 || !q || !!this.busy || !!this.missed;
    none.textContent = none.hidden ? "" : `No project matches “${q}”.`;
    this.note();
  }

  /** The line under the list: what it waits for, what got no answer, or that there is more than it can show. */
  note() {
    const line = this.querySelector(".pj-more"), all = known(), q = this.search.value.trim();
    line.innerHTML = this.busy ? (this.busy === "search" ? "Searching all your projects…" : "Loading more projects…")
      : this.missed === "search" ? `We couldn't search all your projects.${again("Try again")}`
      : this.missed === "older" ? `We couldn't load more projects.${again("Try again")}`
      : all && all.more && !all.next && !q ? `Showing your ${all.items.length} newest projects.` : "";
    line.hidden = !line.innerHTML;
    const b = line.querySelector(".pj-again");
    if (!b) return;
    b.addEventListener("click", () => {
      const was = this.missed;
      this.missed = "";
      if (was === "search") this.look(q, this.found ? this.found.next : ""); else this.fill(Infinity);
    });
  }
}

/* ------------------------------------------------------------------ <hexera-recent>: the sidebar's newest projects */

class RecentProjects extends HTMLElement {
  connectedCallback() {
    if (this.__on) return;
    this.__on = true;
    this.say("Loading…");
    this.off = subscribe((d, news) => this.hear(d, news), () => this.limit);
    const tick = () => { if (document.visibilityState !== "hidden") this.load(); };
    tick();
    this.timer = setInterval(tick, RECENT_POLL_MS);
    this.onChanged = () => this.hear(known());
    globalThis.addEventListener(CHANGED, this.onChanged);
  }

  disconnectedCallback() {
    if (this.off) this.off();
    clearInterval(this.timer);
    globalThis.removeEventListener(CHANGED, this.onChanged);
    this.__on = false;
  }

  // a property as well as an attribute: React hands an element of ours a value it has a property for as that property
  get limit() { return Number(this.getAttribute("limit")) || 8; }
  set limit(n) { this.setAttribute("limit", n); }

  say(words, retry = false) {
    this.innerHTML = `<p class="sidebar__empty">${words}${retry ? again("Try again") : ""}</p>`;
    if (retry) this.querySelector(".pj-again").addEventListener("click", () => { this.say("Loading…"); this.load(); });
  }

  async load() {
    if (!await read() && !known()) this.say("Couldn't load your projects.", true);
  }

  hear(d, { waiting = false } = {}) {
    if (!d && waiting) this.say("No answer yet. Asking again…");
    if (!d || waiting) return;
    try { this.draw(d); } catch (e) {
      console.error("the recent projects were not drawn", e);
      this.say("Couldn't show your projects.", true);
    }
  }

  draw(d) {
    const base = this.getAttribute("runs-href") || "/runs";
    const items = d.items.slice(0, this.limit);
    if (!items.length) { this.say("No projects yet."); return; }
    const here = location.pathname + location.search, now = Date.now();
    this.innerHTML = `<ul class="sidebar__runs">` + items.map((p) => {
      try { return this.line(p, base, here, now); } catch (e) {
        console.error("a recent project was not drawn", e);
        return "";                                   // (the Projects page has its row and says so)
      }
    }).join("") + `</ul>`;
  }

  line(p, base, here, now) {
    const href = projectHref(p, base);
    const current = here === href || p.runs.some((r) => location.pathname === `${base}/${r.id}`)
      || (!!p.session_id && new URLSearchParams(location.search).get("session") === p.session_id);
    return `<li><a class="sidebar__run${current ? " sidebar__run--current" : ""}" href="${esc(href)}"`
      + `${current ? ` aria-current="page"` : ""} title="${esc(`${p.title} - ${p.verdict}`)}" data-id="${esc(p.id)}">`
      + `<span aria-hidden="true" class="sidebar__dot${DOT[p.tone] ? ` sidebar__dot--${DOT[p.tone]}` : ""}"></span>`
      + `<span class="sidebar__run-title">${esc(p.title)}</span><span class="sr-only">, ${esc(p.verdict)}</span>`
      + `<span class="sidebar__run-age">${esc(ageWords(p.updated_at, now))}</span></a></li>`;
  }
}

if (!customElements.get("hexera-projects")) customElements.define("hexera-projects", ProjectsList);
if (!customElements.get("hexera-recent")) customElements.define("hexera-recent", RecentProjects);
