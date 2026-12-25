// Responsibility: The projects the lists show (GET /api/v1/projects: one row per part's conversation, its runs
//                 inside), shared by every list on the page: the newest rows, as many as the lists need; the older ones
//                 when asked for; what a search finds, among all of them; one project's title; and a rename that
//                 persists and tells every list at once.
// Boundaries: HTTP through api/client.js. A question that gets no answer is given up and asked again, and asked at once
//             when the page is seen again or the network is back; it fails only after PATIENCE_MS. Never throws.
import { apiFetch, headers } from "../api/client.js";

const PATH = "/api/v1/projects";
/** How long a read keeps trying before the list says it could not load: a cold API answers in about 20 s. */
export const PATIENCE_MS = 60000;
/** How long one try may stay without an answer: the slowest answer measured, 4.5 s with eight lists asked for at once.
 *  Each further try may take twice as long, so a slow API still gets to answer and a dead connection is left soon. */
export const TRY_MS = 4500;
/** Waits between tries, in ms; the last one repeats. */
const BACKOFF = [800, 1500, 3000, 5000, 8000];
/** The page's event when a project changed here: detail {id, title, name}. */
export const CHANGED = "hexera:project-changed";

let last = null;             // {items, more, next}: every row loaded, the newest first
let stamp = { rows: 0, etag: "" };   // the last answer to "the newest `rows`", to ask whether it still holds
let reading = null, going = null;    // the newest rows and the older ones, while they are asked for
const lists = new Map();     // fn -> how many of the newest rows that list needs, asked at each read
const open = new Set();      // the questions without an answer yet: each one's "ask again now"

function emit(news) {
  for (const fn of lists.keys()) {
    try { fn(last, news); } catch (e) { console.error("a list of projects was not drawn", e); }
  }
}

/** A try got no answer and the question is asked again: the lists that have nothing yet say so. */
const waiting = () => emit({ waiting: true });

/** The page is seen again, or the network is back while it is: whatever waits for an answer is asked again now. */
function anew() {
  if (document.visibilityState === "hidden") return;
  for (const again of open) again();
  read();
}

/** fn(data, {same, waiting}) after every read and every change (`same`: nothing changed but the time), and `waiting` when
 *  a read got no answer and is asked again; called at once with what is already known. `rows()` is how many of the
 *  newest projects this list needs. Returns off(). */
export function subscribe(fn, rows) {
  if (!lists.size) {
    document.addEventListener("visibilitychange", anew);
    globalThis.addEventListener("online", anew);
  }
  lists.set(fn, rows);
  if (last) fn(last, {});
  return () => {
    lists.delete(fn);
    if (lists.size) return;
    document.removeEventListener("visibilitychange", anew);
    globalThis.removeEventListener("online", anew);
  };
}

export function known() { return last; }

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** One try, of at most `limit` ms: {ok, body, etag} | {same} | {ok: false, retry} (retry false for an answer that will
 *  not change). `stop` gives it up. */
async function once(url, opts, limit, stop = new AbortController()) {
  const late = setTimeout(() => stop.abort(), limit);
  const given = new Promise((r) => stop.signal.addEventListener("abort", () => r({ ok: false, retry: true })));
  const answer = async () => {
    try {
      const r = await apiFetch(url, { ...opts, signal: stop.signal });
      if (r.status === 304) return { ok: true, same: true };
      if (r.ok) return { ok: true, body: await r.json(), etag: r.headers.get("etag") || "" };
      return { ok: false, retry: r.status >= 500 || r.status === 429 || r.status === 408, status: r.status };
    } catch (e) {
      return { ok: false, retry: !(e && (e.status === 401 || e.status === 403)) };
    }
  };
  try { return await Promise.race([answer(), given]); } finally { clearTimeout(late); }
}

/** A question about the list, asked until it is answered: {body, etag} | {same}, or null once `patience` has passed with
 *  no answer, the answer will not change, or `signal` ended it. `query()` makes the question at each try. */
async function ask(query, { etag = () => "", patience = PATIENCE_MS, signal = null, unanswered = () => {} } = {}) {
  let since = Date.now(), turn = 0, stop = null, wake = () => {};
  const again = () => { since = Date.now(); turn++; stop?.abort(); wake(); };
  signal?.addEventListener("abort", again);
  open.add(again);
  try {
    for (let i = 0; ; i++) {
      const mine = turn, left = patience - (Date.now() - since), have = etag();
      stop = new AbortController();
      const got = await once(`${PATH}?${new URLSearchParams(query())}`,
        { headers: { ...headers(), ...(have ? { "If-None-Match": have } : {}) } }, Math.min(TRY_MS * 2 ** i, left), stop);
      if (signal?.aborted) return null;
      if (mine !== turn) { i = -1; continue; }
      if (got.same || (got.ok && got.body && Array.isArray(got.body.items))) return got;
      const wait = BACKOFF[Math.min(i, BACKOFF.length - 1)];
      if (!got.retry || Date.now() - since + wait >= patience) return null;
      unanswered();
      await Promise.race([sleep(wait), new Promise((r) => { wake = r; })]);
      if (mine !== turn) i = -1;
    }
  } finally { open.delete(again); }
}

/** The newest rows as just read, followed by the older ones that were loaded before. Those stand only when the last new
 *  row was there already as it is: then nothing lies between. */
function joined(head) {
  const end = head.items[head.items.length - 1];
  const at = last && head.next && end ? last.items.findIndex((p) => p.id === end.id && p.updated_at === end.updated_at) : -1;
  const older = at < 0 ? [] : last.items.slice(at + 1);
  return older.length ? { items: [...head.items, ...older], more: last.more, next: last.next } : head;
}

const listed = (body) => ({ items: body.items, more: !!body.more, next: body.next || null });

/** Read the newest projects, as many as the lists on the page need (shared: a read already going is joined). Resolves
 *  with the data, or null when there was no answer. Asked again, it says what it has, and an unchanged list is not sent. */
export function read({ patience = PATIENCE_MS } = {}) {
  if (reading) return reading;
  const most = () => Math.max(1, ...[...lists.values()].map((rows) => rows()));
  let rows = 0;
  reading = (async () => {
    await null;              // (the page's lists come up together: one question for all of them)
    const got = await ask(() => ({ limit: rows = most() }),
      { patience, unanswered: waiting, etag: () => (last && stamp.rows === most() ? stamp.etag : "") });
    if (!got) return null;
    if (!got.same) {
      last = joined(listed(got.body));
      stamp = { rows, etag: got.etag };
    }
    emit({ same: !!got.same });
    return last;
  })().finally(() => { reading = null; });
  return reading;
}

/** Load the `rows` projects after the last one loaded. Resolves with the data, or null when there was no answer. */
export function older(rows) {
  if (going) return going;
  if (!last || !last.next) return Promise.resolve(last);
  const before = last.next;
  going = ask(() => ({ limit: rows, before })).then((got) => {
    if (!got) return null;
    if (last.next !== before) return last;       // (the list was read anew meanwhile, and ends elsewhere)
    const have = new Set(last.items.map((p) => p.id)), more = listed(got.body);
    last = { ...more, items: [...last.items, ...more.items.filter((p) => !have.has(p.id))] };
    emit({});
    return last;
  }).finally(() => { going = null; });
  return going;
}

/** What a search finds among all of the user's projects: `rows` of them, after `before` when it goes on: {items, more,
 *  next}, or null when there was no answer or `signal` ended it. */
export async function search(q, { rows, before = "", signal }) {
  const got = await ask(() => ({ limit: rows, q, ...(before ? { before } : {}) }), { signal });
  return got && listed(got.body);
}

/** One project's title for the top bar ({id, title, name, file}), or null. */
export async function project(sid) {
  if (!sid) return null;
  const got = await once(`${PATH}/${encodeURIComponent(sid)}`, { headers: headers() }, PATIENCE_MS);
  return got.ok ? got.body : null;
}

/** Rename a project (empty = its file's name again). Resolves with the project as it reads now, or null when the
 *  server did not take it. Every list on the page hears of it at once. */
export async function rename(sid, name) {
  const got = await once(`${PATH}/${encodeURIComponent(sid)}`,
    { headers: headers(), method: "PATCH", body: JSON.stringify({ name }) }, PATIENCE_MS);
  if (!got.ok || !got.body) return null;
  const p = got.body;
  if (last) {
    last = { ...last, items: last.items.map((x) => (x.session_id === p.session_id ? { ...x, title: p.title, name: p.name } : x)) };
    emit({});
  }
  try { globalThis.dispatchEvent(new CustomEvent(CHANGED, { detail: p })); } catch { /* no window */ }
  return p;
}
