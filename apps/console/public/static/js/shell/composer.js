// Responsibility: Own the user's two inputs - the geometry upload and the chat composer.
// Boundaries: listeners are registered only when it is mounted, and it owns the state of its own controls.

/* The user's two inputs: the geometry upload and the chat composer.
 *
 * It wires DOM listeners, calls endpoints, and reports what happened. It owns the
 * enabled/disabled presentation of its own controls and nothing else - it used to also mutate
 * the URL, start the pipeline and hold `sessionId` as a global.
 *
 * Every listener is registered by `mountComposer`, called once by the entrypoint. Before, they
 * were registered at import time, so importing this file attached handlers.
 */
import { ASSEMBLY_UPLOAD_MAX_BYTES, approveCard, changeCard, chatStreamUrl, chatTicket, confirmGeometryCheck, getCardState, getChatHistory, getEngineerReply, getGeometryCheck, retryGeometryCheck, saveCard, stopReading, sendMessage, setCardRepair, uploadAssembly, uploadGeometry, workingOnCard }
  from "../api/endpoints.js";
import { acceptAttribute, isOfferable, loadIntakeFormats, refusalCopy, shortSupportedCopy, supportedCopy }
  from "./intake_formats.js";
import { get as getState, isTerminal, set as setState, watch } from "../core/state.js";
import { goesOnLater } from "../render/geometry_form.js";
import { flushIntake, intakeBox } from "../viewer/intake_view.js";
import { startAsks, startFormats, startOn, startSays } from "../viewer/start_view.js";
import * as chips from "./chips.js";
import { busy } from "../core/press.js";
import { followOwner as followAttachTip, idle, mountAttach, onPartFiles, onPickPart, say as sayUnder, sentRows } from "./attach.js";
import { RETRY_WORDS, createTurn } from "../render/thinking.js";
import { onStopReading, showPart, showReading } from "./reading_line.js";
import * as wsReg from "../workspace/registry.js";
import { stopTurn as stopTalk } from "../api/workspace.js";


const MAX_INPUT_HEIGHT = 140;

const $ = (id) => document.getElementById(id);

let deps = {
  notice: { show() {}, },
  chat() {},
  // a reply's place at the foot of the conversation, with the one mark (render/stage.pending; returns its element)
  pending() { return null; },
  // NOTE-19: the reply comes later, with the card's poll of the reading - "Reading…" is handed over until then
  replyLater(el) { if (el && el.remove) el.remove(); },
  brief() {},
  onJobStarted() {},
  // CHAT-llm13: a change asked in the chat on the delivered mesh started a run that revises it (run as a change)
  onChangeStarted() {},
  // the geometry check's labelled picture and proposal, with the confirm action to call
  geometryCheck() {},
  // the buttons under an application question (what the mesh is for, an FEA part's analysis
  // type), and the function that sends the picked answer
  choices() {},
  // the part's live card as the server last sent it (null: none)
  card() {},
  // the upload opened a session: the page's address names it, so a reload reopens the conversation
  sessionStarted() {},
};
export function configureComposer(d) { deps = { ...deps, ...d }; }

/* OPUS OWNS THE PART (application/engineer_chat.owns): the server says so in its own field `opus` (a boolean) on the
   part check and on the conversation's history - a reloaded run page included - and on every card it sends
   (`brief.mesh_plan.engineer`, api/v1/chat OPUS_BRIEF - any other card is an older route's). There the chat is the only
   input: Opus asks in its own words, so no question buttons are drawn, no words are sent in the user's name, and
   nothing but the card's Proceed starts a run. The `opus` field, when there, is the answer; a card says it only when
   the field is not there; an answer with neither leaves the page's state as it was (state.js keeps it per
   conversation), so a missing flag never brings the older inputs back. */
export function noteOwner(d) {
  if (!d) return;
  if (typeof d.opus === "boolean") setState.opus(d.opus);
  else {
    const b = d.brief;
    if (b && typeof b === "object") setState.opus(!!(b.mesh_plan && b.mesh_plan.engineer));
  }
  followOwner();
}
/** THE BOX SAYS WHO ANSWERS (wave 11, console D5): "Message Opus" only on a part Opus owns; everywhere else - a kept
 *  route's older intake, a page with no part yet - "Message Hexera" (the box's own aria-label). */
export const OPUS_PROMPT = "Message Opus";
export const HEXERA_PROMPT = "Message Hexera";
export function messagePrompt() { return getState.opus() ? OPUS_PROMPT : HEXERA_PROMPT; }
/* the idle box follows the owner as the server says it (a run's own prompt, "Generating the mesh…", stays) */
function followOwner() {
  const i = $("chat-input");
  if (i && (i.placeholder === OPUS_PROMPT || i.placeholder === HEXERA_PROMPT)) i.placeholder = messagePrompt();
  followAttachTip();
}
/** The buttons under an application question - only on the routes with no Opus path (a shell, a thermal model). */
function offerChoices(list) { deps.choices(getState.opus() ? [] : (list || []), sendText); }

/* THE PART'S ONE LIVE CARD (application/card_rule): what its Proceed would start, as the server last sent it to this page.
   Every answer that can change it carries it (`card`), and the server's live_card push says to read it again. With it
   goes how the part's reading goes (`part_reading`, GET /chat/card only). Both are drawn in the one slot above the chat
   box (workspace/chat/live_card.js), which hears them as a "live_card" push with the card on it. */
let _card = null, _reading = null, _readSid = null, _readTimer = null, _saving = null;
const READ_POLL_MS = 1500;
/* ...and once its basics are read, when nothing waits for the rest */
const REST_POLL_MS = 4000;
const readAgain = (sessionId, times = 1) => {
  _readTimer = setTimeout(() => refreshCard(sessionId), times * (_reading.basics ? REST_POLL_MS : READ_POLL_MS));
};
/* (said until the part's mesh is started: the run measures all of it itself) */
const readingSaid = () => (getState.jobId() || (_card && _card.state === "approved") ? null : _reading);
const drawReading = () => showPart(readingSaid(), !!_card && _card.state === "waiting");
export function noteCard(card) {
  if (card === undefined) return;
  _card = card || null;
  deps.card(_card);
  drawReading();
  watchClosed();
  wsReg.emitPush({ status: "live_card", card: _card, part_reading: readingSaid() });
}
/* A CARD CLOSED FOR SOMETHING THAT ENDS BY ITSELF (Opus checks the plan, a run goes). That end is pushed, and nothing is kept
   for a page the push did not reach: the card is read again too, each time after twice as long. */
let _closedTimer = null, _closedWait = REST_POLL_MS;
function watchClosed() {
  clearTimeout(_closedTimer);
  const sessionId = getState.sessionId();
  if (!sessionId || !_card || _card.state !== "waiting" || _card.can_approve !== false || _card.missing_row) { _closedWait = REST_POLL_MS; return; }
  _closedTimer = setTimeout(() => {
    _closedWait *= 2;
    if (turnGoing()) _cardOwed = true; else refreshCard(sessionId);
  }, _closedWait);
}
/** The live card this page holds, or null. */
export function liveCard() { return _card; }
export async function refreshCard(sessionId = getState.sessionId()) {
  if (!sessionId) return null;
  clearTimeout(_readTimer);
  try {
    const d = await getCardState(sessionId);
    if (getState.sessionId() === sessionId) {
      const was = _readSid === sessionId ? _reading : null;
      _reading = d.part_reading || null; _readSid = sessionId;
      drawReading();
      noteCard(d.card);
      // WHILE THE PART IS READ the slot follows the reading, and stops asking once it is read
      if (_reading && _reading.state === "running") readAgain(sessionId);
      wokeOpus(sessionId, was, _reading);
    }
  } catch {
    // (the next answer carries it: while the part is read it is asked for again, so the line never stands on an old one)
    if (getState.sessionId() === sessionId && _reading && _reading.state === "running") readAgain(sessionId, 2);
  }
  return _card;
}
/* OPUS FROM THE UPLOAD ON (Areen, 18 Dec): the part's basics being read, or its reading ending, may wake Opus
   (engineer_chat.wake_reading) - a turn nobody typed. Its key comes with the reading (`reply_key`); a page that saw the
   reading run without it follows it as any turn (its unasked push may have drawn it already). One that was there when the
   page first looked (a reload) is left to the history, which keeps the reply. */
function wokeOpus(sessionId, was, now) {
  if (!was || was.state !== "running" || !now) return;
  const key = now.reply_key ? String(now.reply_key) : "";
  if (!key || key === String(was.reply_key || "") || _keysSeen.has(key)) return;
  keyTurn(newTurn(sessionId, { unasked: true }), key);
}
/** An edit on the card, before any Save: told to the server once the typing rests, with the rows changed so far, and else at most
 *  once a minute (workingOnCard). The next message carries them too (sendText). */
const WORKING_EVERY_MS = 60000, TYPING_RESTS_MS = 400;
let _working = { sessionId: "", at: 0, rows: "[]" }, _inHand = { sessionId: "", rows: [] }, _resting = 0;
function atWorkOnCard(rows = []) {
  const sessionId = getState.sessionId();
  if (!sessionId) return;
  _inHand = { sessionId, rows };
  clearTimeout(_resting);
  _resting = setTimeout(() => {
    const said = JSON.stringify(rows), now = Date.now();
    if (_working.sessionId === sessionId && _working.rows === said && now - _working.at < WORKING_EVERY_MS) return;
    _working = { sessionId, at: now, rows: said };
    workingOnCard(sessionId, rows).catch(() => { _working.rows = ""; /* (said again with the next change) */ });
  }, TYPING_RESTS_MS);
}
/** THE CARD'S SAVE (Areen, 21 Dec: "Save, then Proceed"): the user's edits on the card, written as the same card's
 *  next revision - the repair pick first when it changed (its own route), then the form's ops (application/card_form).
 *  Nothing goes into the chat and nothing starts. One save after another, and a press waits for the last. Resolves to
 *  {ok, line, rows}: `rows` [{op, id, why}] are the values that can't work, each said on its own row; `line` the one
 *  plain line when the Save was not taken. The card as the server has it after is drawn either way. */
export function saveCardEdits({ repair = null, ops = [] } = {}) {
  const sessionId = getState.sessionId();
  const save = async () => {
    if (!sessionId || !_card) return { ok: false, line: "Nothing is waiting for Proceed.", rows: [] };
    try {
      if (repair && _card.repair && repair !== _card.repair.choice) {
        const d = await setCardRepair(sessionId, _card.id, _card.revision, repair);
        if (getState.sessionId() === sessionId) noteCard(d.card || null);
      }
      if (ops.length && _card) {
        const d = await saveCard(sessionId, _card.id, _card.revision, ops);
        if (getState.sessionId() === sessionId) noteCard(d.card || null);
        // (what the Save changed of the part itself is drawn on it)
        if (ops.some((o) => String(o.key || "").startsWith("part."))) followCheckAfterWords(sessionId);
      }
      return { ok: true, line: "", rows: [] };
    } catch (e) {
      if (e && "card" in e) noteCard(e.card); else await refreshCard(sessionId);
      const rows = (e && Array.isArray(e.rows)) ? e.rows : [];
      if (!_card && e && e.message) sayUnder("chat", e.message);      // (the slot that would say it is gone)
      return { ok: false, rows, line: rows.length ? "" : (e && e.status !== 401 && e.message) || "That did not save. Save again." };
    }
  };
  const mine = (_saving || Promise.resolve()).then(save, save);
  _saving = mine;
  mine.finally(() => { if (_saving === mine) _saving = null; });
  return mine;
}
let _pressing = false;
/** ONLY THE CARD'S PROCEED STARTS ANYTHING (Areen, 18 Dec): the press goes with the id and the revision of the card on
 *  screen, so one that changed meanwhile is refused and shown as it is now. `of`: the card the button stands on
 *  ({study} | {version} | {}), never another one's; `of.seen`: that card as it is drawn, when it is the slot's own. `tell(line)`: where a press that started nothing says why (the
 *  slot's card itself), else the line under the chat box (the box's own notice, never drawn as Opus speaking). A
 *  Save still on its way goes first. Resolves to whether it started. The approved card goes into the
 *  conversation as the record (it stands for the press: no "Proceed" line is said). */
export async function pressCard(of = {}, tell = (line) => sayUnder("chat", line)) {
  const sessionId = getState.sessionId();
  if (!sessionId || _pressing) return false;
  _pressing = true;
  try {
    if (_saving) await _saving;
    const now = _card || await refreshCard(sessionId), card = now && of.seen && of.seen.id === now.id ? of.seen : now;
    const ref = of.study ?? of.version ?? null;
    if (!card || (ref != null && String(card.ref) !== String(ref))) {
      await refreshCard(sessionId);
      tell(_card ? `That card is out of date. The one waiting now is "${_card.title}".`
        : "Nothing is waiting for Proceed.");
      return false;
    }
    // a change on the part's panel still on its way goes first: what starts is what is on screen
    await flushIntake();
    const d = await approveCard(sessionId, card.id, card.revision, !!card.note);
    sayUnder("chat", "");
    noteCard(d.card);
    // (the part's list of builds is read again at once: the new one is in the tree while it runs)
    window.dispatchEvent(new CustomEvent("hexera:run-started", { detail: { sessionId } }));
    if (d.change_of && d.job_id) {
      if (d.reply) deps.chat("assistant", d.reply);
      deps.onChangeStarted(d.change_of, d.job_id, { sessionId });
    } else if (d.job_id) deps.onJobStarted(d.job_id);
    else if (d.reply) deps.chat("assistant", d.reply);
    return true;
  } catch (e) {
    if (e && "card" in e) noteCard(e.card); else await refreshCard(sessionId);
    if (!e || e.status !== 401) tell((e && e.message) || "That did not start. Press Proceed again.");
    return false;
  } finally { _pressing = false; }
}

/** CHANGE IT FOR THE NEXT RUN (a started card whose run is over): the same plan waits again above the box, and the part
 *  opens with its openings, both changed as before the first run. Nothing starts. */
export async function changeForNext() {
  const sessionId = getState.sessionId(), card = _card;
  if (!sessionId || !card || !card.can_change) return;
  try {
    const d = await changeCard(sessionId, card.id, card.revision);
    if (getState.sessionId() !== sessionId) return;
    sayUnder("chat", "");
    noteCard(d.card || null);
    partBack();
  } catch (e) {
    if (e && "card" in e) noteCard(e.card); else await refreshCard(sessionId);
    if (!e || e.status !== 401) sayUnder("chat", (e && e.message) || "That did not open. Press Change again.");
  }
}
/** Whether the part of the plan that waits is off the screen while a run's mesh has its place. */
export function partAway() {
  const box = intakeBox();
  return getState.opus() && !!getState.jobId() && !(box && !box.hidden);
}
/** THE PART BACK ON SCREEN beside the plan that waits, in the mesh's place (the mesh is a click away in the builds). */
export function partBack() {
  const sessionId = getState.sessionId(), box = intakeBox();
  if (!sessionId) return;
  if (!box) { reopenStage(sessionId); return; }
  for (const v of box.parentElement.querySelectorAll(":scope > .viewer")) v.hidden = v !== box;
  window.dispatchEvent(new Event("resize"));
}

/** A PAGE WITH NO PART YET: the box is open from the start. What is typed waits for the part (holdWords). */
export function openForPart() {
  $("chat-input").disabled = false;
  setPlaceholder(messagePrompt());
  syncSend();
}

export function enableInput() {
  const i = $("chat-input");
  i.disabled = false;
  i.placeholder = messagePrompt();
  followAttachTip();
  $("send-btn").disabled = false;
  i.focus();
  syncSend();
}

export function disableInput() {
  $("chat-input").disabled = true;
  $("send-btn").disabled = true;
}

export function setPlaceholder(text) { $("chat-input").placeholder = text; }

/** A RUN IS GOING: the box says so, and STAYS OPEN (live run 1, 15 Dec: a box closed for the whole run made every
 *  message sent during a run impossible). What is typed now goes to the run as it stands - the mesh engineer takes it
 *  into the mesh it is building, any other route answers it - and the run's own Stop stays on its box. */
export const RUN_GOING = "Generating the mesh…";
/** ...and for a "Repair CAD only" run, which makes no mesh. */
export const REPAIR_GOING = "Repairing your CAD…";
/** ...and for a run waiting for the customer's review. */
export const REVIEW_WAITING = "Waiting for your review…";
/** A RUN'S STATUS SPEAKS ONLY IN A BOX SHOWING A RUN PROMPT. A box open for a reply, or one asking something else
 *  ("Finish on the panel →"), is left alone. Returns whether the prompt changed. */
const RUN_PROMPTS = new Set([RUN_GOING, REPAIR_GOING, REVIEW_WAITING]);
export function promptForRun(text) {
  const box = $("chat-input");
  if (!box || !RUN_PROMPTS.has(box.placeholder)) return false;
  setPlaceholder(text);
  return true;
}
/** A RUN STARTED OR REOPENED: the box says the run is going and stays open, Send with it (see RUN_GOING). */
export function holdForRun({ keepPrompt = false } = {}) {
  clearNewRunOffer();
  const i = $("chat-input");
  if (i) i.disabled = false;
  if (!keepPrompt) setPlaceholder(RUN_GOING);
  syncSend();
}

/** THE FILE A RUN MESHES, named by the server. The label was only ever filled by this page's own
 *  upload, so a reload - or a run opened from a link - named no file beside a
 *  run that plainly had one. A page that holds an upload of its own keeps naming that upload. */
export function showRunFile(name) {
  const lbl = $("file-label");
  if (!name || !lbl || getState.sessionId()) return;
  lbl.textContent = lbl.title = name; lbl.className = "ready";
}

function autoResize(el) {
  el.style.height = "auto";
  el.style.height = Math.min(el.scrollHeight, MAX_INPUT_HEIGHT) + "px";
}

/** SEVERAL FILES AT ONCE are one assembly: each part in its own file, placed by its own coordinates.
 *  One file goes the usual way. */
function uploadFiles(list) {
  const files = Array.from(list || []);
  if (files.length > 1) return upload(files[0], files);
  if (files.length === 1) return upload(files[0]);
  return null;
}

/* THE NEXT PART FROM A FINISHED CONVERSATION (Areen's propeller run, 15 Dec: a file attached after the run was refused
   with "The run has already started"). A CAD file attached, pasted or dropped once this conversation's run has ended
   is a new part: it starts on a fresh page, exactly as New run starts one, and is uploaded there at once. The file
   crosses the page change in this browser's own storage (IndexedDB keeps a File whole), never through a server, and
   a handoff older than a minute is dropped unread. */
const PART_SUFFIX = /\.(step|stp|iges|igs|brep|brp|x_t|x_b|sat|sab|stl|obj|ply|3mf|ecxml)$/i;
const PART_DB = "hexera-next-part", PART_KEY = "next", PART_FRESH_MS = 60000;

export function isPartFile(file) { return PART_SUFFIX.test(String((file && file.name) || "")); }

function finishedConversation() { return !!(getState.sessionId() && getState.jobId() && isTerminal()); }

function newPartPage() { return globalThis.__HEXERA_ROUTED__ ? "/runs/new" : location.pathname; }

function partDb() {
  return new Promise((ok, no) => {
    const r = indexedDB.open(PART_DB, 1);
    r.onupgradeneeded = () => r.result.createObjectStore("files");
    r.onsuccess = () => ok(r.result);
    r.onerror = () => no(r.error);
  });
}

function partTx(mode, work) {
  return partDb().then((db) => new Promise((ok, no) => {
    const tx = db.transaction("files", mode);
    const out = work(tx.objectStore("files"));
    tx.oncomplete = () => { db.close(); ok(out && "result" in out ? out.result : undefined); };
    tx.onerror = () => { db.close(); no(tx.error); };
  }));
}

/** Hand `files` to a fresh page as the next part and go there (true), or false when this is not a finished
 *  conversation or nothing in `files` is a part. */
export function newPartFrom(files) {
  const parts = Array.from(files || []).filter(isPartFile);
  if (!parts.length || !finishedConversation()) return false;
  const to = newPartPage();
  partTx("readwrite", (st) => st.put({ files: parts, at: Date.now(), to }, PART_KEY))
    .then(() => { location.assign(to); },
          () => deps.notice.show("That part could not be opened here. Press New run and upload it.", "error"));
  return true;
}

/** On a fresh page: the part a finished conversation handed over, uploaded as if picked (once, and only fresh). */
async function takeNextPart() {
  if (getState.sessionId() || location.search) return;
  let got = null;
  try {
    got = await partTx("readwrite", (st) => { const g = st.get(PART_KEY); st.delete(PART_KEY); return g; });
  } catch { return; }
  if (!got || !got.files || !got.files.length || got.to !== location.pathname) return;
  if (Date.now() - Number(got.at || 0) > PART_FRESH_MS) return;
  uploadFiles(got.files);
}

/* WHY A FILE WAS NOT TAKEN, where the user is looking: in the empty view with the invitation back, or as a notice on a
   page that already has something on screen. It stays until the next upload: a refusal says what to do instead, and
   that takes longer to read, and to act on, than a line that fades. */
function refuse(why) {
  if (startOn()) startAsks(why);
  else deps.notice.show(why, "error", { sticky: true });
}

/* how the upload goes: in the empty view, or as a line on a page that already has something on screen */
function uploadSays(words) {
  if (startOn()) startSays(words);
  else deps.notice.show(words, "info", { sticky: true });
}

let _up = null;      // the upload on its way: its AbortController

async function upload(file, many) {
  // A FINISHED CONVERSATION'S NEXT PART: dropped on the page, it starts as New run starts one
  if (getState.sessionId() && newPartFrom(many || [file])) return;
  // One geometry per session, whatever the route in: a drag-and-drop reaches here directly and would
  // otherwise replace the file the intake conversation was built on.
  if (getState.sessionId()) {
    deps.notice.show("This session is already meshing " + $("file-label").textContent
      + ". Start a new session to use different geometry.", "warn");
    return;
  }
  // one part at a time: a second file while the first is on its way is not taken (the view says what is going up)
  if (_up) return;
  const up = _up = new AbortController();
  try { await uploadPart(file, many, up.signal); } finally { if (_up === up) _up = null; }
}

/** STOP (Areen, 22 Dec): the user quits the upload or the reading at any moment. An upload on its way: the page is free for
 *  another file at once. A part being read: its work ends on the server, then the page is a new part's. */
async function quitReading() {
  const sid = getState.sessionId();
  if (sid) {
    await stopReading(sid);
    location.assign(newPartPage());
    return;
  }
  if (!_up) return;
  _up.abort(); _up = null;
  $("step-file-input").value = "";      // (the same file can be picked again)
  _reading = null; noteCard(null);
  const lbl = $("file-label");
  lbl.textContent = ""; lbl.title = ""; lbl.className = "";
  if (startOn()) startAsks(); else deps.notice.clear?.();
}

async function uploadPart(file, many, signal) {
  // Advisory only - the SERVER validates every upload. When capability data cannot be fetched
  // the file is offered anyway and refused server-side if unsupported, so a degraded fetch
  // never becomes the security boundary.
  const intake = await loadIntakeFormats();
  if (signal.aborted) return;
  const bad = (many || [file]).find((f) => !isOfferable(f.name, intake));
  if (bad) file = bad;
  if (many && !bad && many.reduce((n, f) => n + f.size, 0) > ASSEMBLY_UPLOAD_MAX_BYTES) {
    refuse("Several files go up together up to " + Math.round(ASSEMBLY_UPLOAD_MAX_BYTES / 1048576)
      + " MB in all. For a bigger assembly, export it as one STEP file and upload that.");
    return;
  }
  if (!isOfferable(file.name, intake)) {
    // A native CAD file (a SolidWorks part, a Creo assembly...) is told which export to upload
    // instead, in the server's own words.
    if (startOn()) startAsks(refusalCopy(file.name, intake));
    else deps.notice.show(refusalCopy(file.name, intake), "error", { sticky: true });
    return;
  }
  // The size limit is the server's to state: a file over it is refused before a byte is sent, in
  // words that say the limit and what to do instead.
  const lbl = $("file-label");
  uploadSays("Uploading…");
  // THE PART IS BEING READ from this moment: the slot above the chat box says so until the server says how it went
  _reading = { state: "running", why: "", seconds: 0, uploading: true };
  noteCard(null);
  lbl.textContent = lbl.title = many ? `${many.length} files (one assembly)` : file.name;
  // A large file travels straight to storage and can take minutes, so the view counts it up,
  // then says what happens while the server reads it back.
  const progress = (p) => {
    if (signal.aborted) return;
    if (p.phase === "sending" && p.total) {
      uploadSays("Uploading… " + Math.min(99, Math.floor((100 * p.sent) / p.total)) + "%");
    } else if (p.phase === "checking") {
      uploadSays("Checking the file…");
    }
  };
  try {
    const d = many ? await uploadAssembly(many) : await uploadGeometry(file, { onProgress: progress, signal });
    // stopped while the server was taking it in: that part is not read, and the page is not its page
    if (signal.aborted) { stopReading(d.session_id).catch(() => {}); return; }
    setState.sessionId(d.session_id);
    deps.sessionStarted(d.session_id);
    if (_reading) _reading = { ..._reading, uploading: false };
    refreshCard(d.session_id);
    lbl.textContent = lbl.title = d.step_filename; lbl.className = "ready";
    // The geometry a session was opened on is FINAL: the intake conversation, the admission
    // verdict and the approved contract are all bound to it, so swapping the file underneath
    // them would silently invalidate every answer given so far. The file input closes with it.
    $("step-file-input").disabled = true;
    // the reading is said in the slot above the chat box, not here: the empty view goes quiet
    if (startOn()) startSays(""); else deps.notice.clear?.();
    clipSays();
    enableInput();
    // WORDS TYPED BEFORE THE PART go now; "Say what you need" is not said to someone who already has
    if (_waiting) sendHeld();
    else if (d.intake_greeting) deps.chat("assistant", d.intake_greeting);
    watchGeometryCheck(d.session_id);
  } catch (e) {
    if (signal.aborted) return;
    _reading = null; noteCard(null);
    lbl.textContent = ""; lbl.title = ""; lbl.className = "";
    if (e.status === 401) startAsks(); else refuse("Upload failed: " + e.message);
  }
}

/* a part that has no drawing of its own here, said in the empty view */
const NOT_DRAWN = "Your part is in. Its mesh will show here.";
/** The notice when the geometry check could not read the file at all. */
export const CHECK_UNREAD = "The geometry check could not read this file. The part carries on in the chat without its reading.";

/* WORDS BEFORE THE PART (Areen, 18 Dec: never lock the box). They stand in the conversation where they were typed, one
   bubble however many lines, and go as one message the moment the part is in. A refused file keeps them waiting. */
let _waiting = null;      // {lines, el}
const HELD_NOTE = "Goes to Opus once your part is in.";
function holdWords(txt) {
  const lines = _waiting ? [..._waiting.lines, txt] : [txt];
  const el = deps.chat("user", lines.join("\n"));
  if (!el) return;
  const note = document.createElement("div");
  note.className = "held-note"; note.textContent = HELD_NOTE;
  el.appendChild(note);
  if (_waiting) _waiting.el.replaceWith(el);
  _waiting = { lines, el };
  const inp = $("chat-input");
  inp.value = ""; autoResize(inp); syncSend();
}
function sendHeld() {
  const { lines, el } = _waiting;
  _waiting = null;
  const note = el.querySelector(".held-note"); if (note) note.remove();
  sendText(lines.join("\n"), { drawn: el });
}

/* the +: before there is a part it opens the part's own file picker, after that the attachments' */
let _wantsPart = false;   // this page is a new part's (a run opened by its link is not, though its view is empty too)
const noPart = () => _wantsPart && startOn() && !getState.sessionId();
function pickPart() {
  if (!noPart()) return false;
  $("step-file-input").click();
  return true;
}
function clipSays() {
  const clip = document.querySelector("#input-inner .attach-clip");
  if (!clip) return;
  if (clip.dataset.tip === undefined) { clip.dataset.tip = clip.title; clip.dataset.name = clip.getAttribute("aria-label") || ""; }
  clip.title = noPart() ? "Add your part" : clip.dataset.tip;
  clip.setAttribute("aria-label", noPart() ? "Add your part" : clip.dataset.name);
}
/** The page has no part and waits for one: its box open, its + and its Browse opening the part's file picker. */
export function waitForPart() { _wantsPart = true; startAsks(); clipSays(); openForPart(); }
export function browseForPart() { $("step-file-input").click(); }

/* THE GEOMETRY CHECK. The worker scouts the upload as soon as it is stored and names the
   stickers once the user has answered the opening question; this polls until the named check is
   ready and hands it to the stage to show. A check that is off, or reads a file it cannot scout,
   simply never appears - the intake asks as it always did. A check that gave up is said so, with
   the way on: try again, or carry on in the chat. The wait is long on purpose: the naming waits
   for the user, and a user may take their time over the first answer. */
/* PROGRESS, NOT A CLOCK: the watch counts only the polls on which nothing is at work (no worker
   step running, nothing new) - a big file drawn and measured for half an hour is watched for as long
   as its worker beats (the server's time box ends a dead one), and an idle check stops after
   forty-five minutes */
const CHECK_POLL_MS = 3000, CHECK_POLL_MAX = 900;
/* OPUS'S TURNS (DESIGN "Console", 20 Dec: copy Claude.ai). Each message is its own turn, and the server answers them in
   the order sent (it queues each at once). A turn's place stands right under its message: nothing while it waits its
   turn, the ONE mark once Opus is on it (at once on the send when nothing else is going), its steps in one group, its
   words as they stream, then the checked reply in its place with the card it made. The pushes come over the chat's
   socket (/ws/chat/{sid}/stream), kept open while the page holds the conversation: the reply route is asked when a
   turn ends, once when the socket (re)opens, every few seconds while there is no socket, and while there is one only
   about a turn it has said nothing of for QUIET_MS (watchTurn). */
let ENGINEER_POLL_MS = 3000, QUIET_MS = 5000;
/* A MESSAGE SENT WHILE A RUN GOES (review 4): once answered, the reply route is asked - slowly - until the server says
   what became of it at the run's end ("followup": "waiting" until then) */
let FOLLOW_UP_POLL_MS = 10000;
/* support hook for the ui tier: a quicker pace for the fallback poll and the follow-up wait, and for a silent socket */
export function setEngineerPoll(ms, quiet) { ENGINEER_POLL_MS = ms || 3000; FOLLOW_UP_POLL_MS = ms || 10000; QUIET_MS = quiet || 5000; }
const _turns = new Map();      // key -> its turn
const _unkeyed = new Set();    // turns sent whose key the send has not answered yet
const _keysSeen = new Set();   // every turn key this page asked about or drew: a late push draws nothing twice
const _early = new Map();      // pushes for a key not known yet (the worker can start before the send answers)
let _push = null;              // {sessionId, ws, open, ready}
let _cardOwed = false;         // the card changed while a turn ran: it shows with that turn's reply
let _stopping = null;          // the turn Stop was pressed for, until it ends
let _seq = 0;

const going = () => [..._unkeyed, ..._turns.values()].filter((t) => !t.ended);
/** Whether Opus has a turn of this page's going or waiting (Send is Stop meanwhile). */
export function turnGoing() { return going().length > 0; }
const running = () => going().filter((t) => t.view.mode === "working").sort((a, b) => b.started - a.started)[0] || null;

/* NEVER TWO MARKS: of the turns Opus is on that have written nothing yet, only the one it started last shows it */
function markRule() {
  const quiet = going().filter((t) => t.view.mode === "working" && !t.view.hasText());
  const last = quiet.sort((a, b) => b.started - a.started)[0] || null;
  for (const t of going()) t.view.mark(t === last);
}
function startTurn(t) {
  if (t.ended) return;
  if (t.view.mode !== "working") { t.view.start(); t.started = ++_seq; }
  markRule(); syncSend();
}
/* THE TALK TURN'S STATE for the workspace (registry.chat.turnRunning / onTurnState): running from a send until its
   answer is in. Each open turn closes once. */
let _turnsOpen = 0;
function openTurn() {
  let open = true;
  _turnsOpen += 1;
  wsReg.setTurnState("running");
  return () => {
    if (!open) return;
    open = false;
    _turnsOpen = Math.max(0, _turnsOpen - 1);
    if (!_turnsOpen) wsReg.setTurnState("idle");
  };
}
/** A turn's place at the foot of the conversation: started (the mark) or waiting its turn (nothing shows). */
function newTurn(sessionId, { start = false, unasked = false } = {}) {
  const el = deps.pending() || document.createElement("div");
  const t = { key: "", sessionId, view: createTurn(el), started: 0, ended: false, unasked, close: openTurn(),
    timer: null, asking: false, again: false, misses: 0 };
  _unkeyed.add(t);
  if (start) startTurn(t); else { t.view.queue(); syncSend(); }
  return t;
}
function keyTurn(t, key) {
  _unkeyed.delete(t);
  if (t.ended) return;
  t.key = key; _turns.set(key, t); _keysSeen.add(key);
  for (const d of _early.get(key) || []) onTurnPush(t, d);
  _early.delete(key);
  // a turn nobody typed that ended while the send was on its way is drawn now
  if (!_unkeyed.size) {
    for (const [k, list] of _early) {
      if (list.some((d) => d.status === "done")) { _early.delete(k); _keysSeen.add(k); drawUnasked(t.sessionId, k); }
    }
  }
  ensurePush(t.sessionId);
  ask(t);
}
function endTurn(t) {
  if (t.ended) return;
  t.ended = true;
  clearTimeout(t.timer);
  _unkeyed.delete(t);
  if (t.key) _turns.delete(t.key);
  if (_stopping === t) _stopping = null;
  t.close();
  markRule(); syncSend();
  if (_cardOwed && !turnGoing()) { _cardOwed = false; refreshCard(t.sessionId); }
}
function dropTurn(t) { if (!t.ended) { t.view.end(); endTurn(t); } }

function onTurnPush(t, d) {
  if (t.ended || !d) return;
  watchTurn(t);
  if (d.status === "thinking") { startTurn(t); if (d.doing) t.view.line(d.doing); }
  else if (d.status === "live") { startTurn(t); t.view.live(d); markRule(); }
  // A MODEL CALL FAILED AND IS TRIED AGAIN: one plain line in the group (said once however often it is pushed)
  else if (d.status === "retrying") { startTurn(t); t.view.line(d.doing || RETRY_WORDS); }
  else if (d.status === "done" || d.status === "failed" || d.status === "stopped") ask(t);
}

/* the reply route, for one turn: what it says now, and the checked reply once it ended */
async function ask(t) {
  if (t.ended) return;
  if (t.asking) { t.again = true; return; }
  if (getState.sessionId() !== t.sessionId) { dropTurn(t); return; }
  t.asking = true;
  let got = null;
  try { got = await getEngineerReply(t.sessionId, t.key); } catch { /* asked again */ }
  t.asking = false;
  if (t.ended) return;
  const s = got && got.status;
  if (s === "done" || s === "failed" || s === "stopped") { settle(t, got); return; }
  if (s === "gone") { dropTurn(t); return; }
  if (s === "thinking") { startTurn(t); if (got.doing) t.view.line(got.doing); }
  if (t.again) { t.again = false; ask(t); return; }
  // (no socket: it is tried again now and then)
  if (!pushOpen(t.sessionId) && ++t.misses % 5 === 0) ensurePush(t.sessionId);
  watchTurn(t);
}
/* NO SOCKET: the route carries the turn, every few seconds. WITH ONE: nothing is kept for a page a push did not reach, so a
   turn the socket has said nothing of for a while is asked about - else a lost "done" leaves the mark turning and Proceed
   closed until the page is loaded again. */
function watchTurn(t) {
  clearTimeout(t.timer);
  if (!t.ended) t.timer = setTimeout(() => ask(t), pushOpen(t.sessionId) ? QUIET_MS : ENGINEER_POLL_MS);
}

/* An Opus reply as the chat draws it: its words and the workspace's additions (steps, cards, answered, about), so
   the packages see it live as they do after a reload (registry.onHistoryMessage) */
function replyMsg(got) {
  const m = { role: "assistant", content: got.reply || "" };
  for (const k of ["steps", "cards", "answered", "about", "thought_s", "stopped"]) if (got[k] != null) m[k] = got[k];
  return m;
}
/* THE CHECKED REPLY takes the turn's place, with its steps folded above it and the card it made or changed */
function settle(t, got) {
  const stopped = got.status === "stopped" || !!got.stopped;
  // a failed turn's line is the server's own (application/engineer_chat NO_ANSWER / LOST_TWICE_REPLY): the console
  // writes no words in Opus's voice of its own (wave 9)
  const text = got.reply || "";
  const steps = Array.isArray(got.steps) && got.steps.length ? got.steps : t.view.lines();
  const msg = replyMsg({ ...got, reply: text, steps, thought_s: got.thought_s ?? t.view.seconds(),
    stopped: stopped || null });
  const streamed = t.view.hasText();
  const bubble = text || stopped
    ? deps.chat("assistant", text, { typed: !streamed && !stopped, msg, at: t.view.el }) : null;
  t.view.settleInto(bubble);
  endTurn(t);
  noteCard(got.card);
  noteOwner(got);
  if (got.brief) deps.brief(got.brief);
  // OPUS OPENED THE PART CHECK AGAIN (the analysis changed, or the openings are marked again): its stage opens
  if (got.restage) { reopenStage(t.sessionId); return; }
  // WHAT OPUS SET ON THE PART CHECK in its turn (an opening, the flow, the leaks: engineer/ws_tools stage_flow,
  // stage_inputs) reaches the open stage now, which sends it on as an amendment once the facts went on
  followCheckAfterWords(t.sessionId);
  // (Opus's reply never starts a run, a typed yes included: only the card's Proceed does - application/card_press)
  followUp(t.sessionId, t.key, got.followup);
}
function followUp(sessionId, key, f) {
  if (f === "waiting") {
    setTimeout(async () => {
      if (getState.sessionId() !== sessionId) return;
      let got = null;
      try { got = await getEngineerReply(sessionId, key); } catch { /* asked again */ }
      followUp(sessionId, key, got ? got.followup : "waiting");
    }, FOLLOW_UP_POLL_MS);
    return;
  }
  // (what the run's end said about a message sent during it: a change it asked for is on the card)
  if (f && typeof f === "object" && f.line) { deps.chat("assistant", f.line); refreshCard(sessionId); }
  // (on Opus's part the run's end asked Opus about it: its reply and its plan's card come as a turn nobody typed)
  if (f && typeof f === "object" && f.reply_key && !_keysSeen.has(String(f.reply_key))) {
    keyTurn(newTurn(sessionId, { unasked: true }), String(f.reply_key));
  }
}
async function drawUnasked(sessionId, key) {
  let got = null;
  try { got = await getEngineerReply(sessionId, key); } catch { return; }
  if (!got || got.status !== "done" || !got.reply || getState.sessionId() !== sessionId) return;
  deps.chat("assistant", got.reply, { typed: true, msg: replyMsg(got) });
  noteCard(got.card);
}

/* THE CHAT'S SOCKET, one per conversation while the page holds it */
function pushOpen(sessionId) { return !!(_push && _push.sessionId === sessionId && _push.open); }
function ensurePush(sessionId) {
  if (typeof WebSocket === "undefined" || !sessionId) return Promise.resolve(false);
  if (_push && _push.sessionId !== sessionId) { try { _push.ws && _push.ws.close(); } catch { /* gone */ } _push = null; }
  if (_push) return _push.ready;
  const mine = { sessionId, ws: null, open: false, ready: null };
  _push = mine;
  const owed = () => [..._turns.values()].filter((t) => !t.ended && t.sessionId === sessionId);
  mine.ready = (async () => {
    const ticket = await chatTicket(sessionId);
    if (!ticket || _push !== mine) { if (_push === mine) _push = null; return false; }
    return new Promise((resolve) => {
      let ws;
      try { ws = new WebSocket(chatStreamUrl(sessionId, ticket)); } catch { _push = null; resolve(false); return; }
      mine.ws = ws;
      // (re)opened: each turn still owed is asked once, for whatever was said while there was no socket
      ws.onopen = () => { mine.open = true; resolve(true); owed().forEach((t) => ask(t)); };
      ws.onmessage = (ev) => {
        let d = null;
        try { d = JSON.parse(ev.data); } catch { return; }
        // (a socket of a conversation this page has left says nothing here, and goes)
        if (getState.sessionId() !== sessionId) { try { ws.close(); } catch { /* gone */ } return; }
        if (d && _push === mine) onPush(sessionId, d);
      };
      ws.onclose = () => {
        mine.open = false;
        if (_push === mine) _push = null;
        resolve(false);
        if (getState.sessionId() === sessionId) owed().forEach((t) => ask(t));   // the poll takes over
      };
      ws.onerror = () => { /* onclose follows */ };
    });
  })();
  return mine.ready;
}
function onPush(sessionId, d) {
  // THE PART'S CARD CHANGED: read at once - or, while Opus answers, with its reply (the card comes with its words)
  if (d.status === "live_card") { if (turnGoing()) _cardOwed = true; else refreshCard(sessionId); return; }
  // THE WORKSPACE'S PUSHES (contract 8.7: view, card, study, worker) go to the packages that listen
  if (wsReg.emitPush(d)) return;
  const key = d.key ? String(d.key) : "";
  if (!key) return;
  const t = _turns.get(key);
  if (t) { onTurnPush(t, d); return; }
  if (_keysSeen.has(key)) return;
  // A TURN NOBODY TYPED (the part's reading ended, a study's round): its place at the foot of the conversation, the
  // mark there, then its reply the same way
  if (d.status === "thinking" && d.unasked) { const u = newTurn(sessionId, { unasked: true }); keyTurn(u, key); onTurnPush(u, d); return; }
  if (d.status === "done" && !_unkeyed.size) { _keysSeen.add(key); drawUnasked(sessionId, key); return; }
  // (a push for a message whose send has not answered yet: kept for it)
  _early.set(key, [...(_early.get(key) || []), d].slice(-40));
}
/** The workspace keeps the chat's socket open while a study runs (its study and worker pushes). It stays open for the
 *  conversation after that. */
export function holdPush(sessionId, on) { if (sessionId && on) ensurePush(sessionId); }

/* STOP: the turn Opus is writing stops; what it wrote stays, marked "Stopped" (its stopped push and reply) */
async function stopTurn() {
  const sessionId = getState.sessionId();
  if (!sessionId || _stopping || !turnGoing() || !getState.opus()) return;
  _stopping = running() || going()[0];
  syncSend();
  try {
    await stopTalk(sessionId);
    _cardOwed = true;            // (the card says it may not have that message: it is read again as the turn ends)
  } catch (e) {
    _stopping = null;
    if (!e || e.status !== 401) sayUnder("chat", (e && e.message) || "Opus could not be stopped just now. Press Stop again.");
  }
  if (_stopping && _stopping.view.mode !== "working") _stopping = null;   // nothing was running: the queue goes on
  syncSend();
}

/* SAID WHEN THE CONFIRMATION BROUGHT NOTHING TO GO ON FROM - only on the routes with no Opus path (a shell, a thermal
   model), whose older intake asks its next question from the confirm. Nothing is ever sent in the user's name: the
   plain fact, then the way on the server says everywhere (contracts/failure_cause.GO_AGAIN, word for word). */
const GO_AGAIN = "To go again, say so in this chat, with anything to change first; the new run starts when you "
  + "press Proceed on its card.";
const PICKUP_FAILED = "Your part is confirmed, but the plan did not come back. " + GO_AGAIN;
/** Whether a turn said anything the user can go on from: words, buttons, a run, or a reply on its way. */
function saysSomething(d) {
  return !!(d && (d.reply || startsRun(d) || (d.choices || []).length || d.reply_later || (d.then && d.then.reply)));
}

/* THE CHAT STAYS OPEN (render first, Areen 10 Dec; it used to close from "drawing your part" until Proceed). The
   server keeps a message typed while the part is checked (application/geometry_hold) and the route's screen goes on
   by itself, so nothing typed can run the intake past it. INFO-ONLY (Areen, 17 Dec): no panel holds the box - a
   thermal model's included - since every panel is information only and the chat is the one place to type. */
// the last refusal of the confirm said in the chat, so a stage trying again says it once
let _refusalSaid = "";
// the open stage, so a flow the user says in the chat (the flow-kind question's buttons) reaches its form
let _stage = null;
/* D1: how long a words-opened flow screen waits on the naming before it goes on by itself with the measured part
   (the model's names are an improvement, not a gate) */
export const NAMING_GRACE_MS = 45 * 1000;
let _namingGraceMs = NAMING_GRACE_MS;
/* support hook for the ui tier: a short grace (null: back to NAMING_GRACE_MS) */
export function setNamingGrace(ms) { _namingGraceMs = ms == null ? NAMING_GRACE_MS : ms; }

/** The stage told what the check now says - and a stage that cannot redraw a line never ends the
 *  watch: the next poll tries again (an exception here used to end the loop, leaving the stage as it
 *  first opened). */
function safeUpdate(stage, d) {
  try { stage.update(d); } catch (e) { console.warn("geometry stage: update failed", e); }
}

/** WORDS AFTER THE PART WENT ON ("it's in inches"): the watch is quiet once the part is answered, so after each reply
 *  the part's open screen is told the check as it now stands - its unit and sizes follow, and the stage sends the
 *  change on. Nothing is drawn or opened here. */
function followCheckAfterWords(sessionId) {
  const stage = _stage;
  if (!stage || !intakeBox()) return;
  getGeometryCheck(sessionId).then((c) => {
    if (c && stage === _stage && getState.sessionId() === sessionId) safeUpdate(stage, c);
  }).catch(() => { /* the next message tries again */ });
}

/** THE STAGE OPENS AGAIN (the analysis changed after it, or the openings are marked again): the part is checked on the
 *  new route's stage. Also after a reload of a finished run's page (chat history's `restage`). */
export function reopenStage(sessionId) {
  enableInput();
  return watchGeometryCheck(sessionId);
}

/** Exported for the ui tier only (it drives the watch over a stood-in network); the upload starts it. */
export async function watchGeometryCheck(sessionId) {
  // the read's progress above the chat box follows the watch, and goes with it (shell/reading_line.js)
  try { return await watchCheck(sessionId); } finally { showReading(null, sessionId); }
}

async function watchCheck(sessionId) {
  // THE STAGE OPENS AS SOON AS THE PART IS MEASURED, with the measuring step's own labels under
  // a banner that says what is happening, and takes the model's labels when they arrive. The
  // user is already turning the part while the model thinks - and can proceed without it.
  let stage = null, stageFailed = false, told = "", stageKind = "", viewFailed = false;
  // THE STAGE FOLLOWS THE ANALYSIS THE USER CHOSE: a check served for another analysis than the
  // open stage's (the purpose settled, or changed, after it opened) re-opens it as that one, so an
  // FEA part never keeps the flow form, its far field and its stickers (shared dev, 3 Nov)
  // ("view": RENDER FIRST - nothing said yet, the part alone with the chat open beside it)
  const kindOf = (d) => (d.thermal ? "thermal" : d.fea || d.route === "fea" ? "fea" : d.route ? "flow" : "view");
  // RENDER FIRST (Areen, 10 Dec) + INFO-ONLY (Areen, 17 Dec): every route's own screen (FEA, internal or external
  // CFD, a thermal model) is the part and one read-only panel - the same screen however the timing fell; it goes on
  // by itself with what the check measured (viewer/geometry_stage autoGo) and the chat stays open; the chat's words
  // change anything, and its plan bar is the one Proceed
  // a flow screen goes on once the part is named and the chat has nothing waiting on the user (through or around)
  // D1 (the yacht, 11 Dec: "Naming what it sees" for 9 min): past NAMING_GRACE_MS of naming it goes on by itself
  // with the measured part; the model's names, when they land later, reach it as an amendment
  let namingSince = 0;
  const pace = (d) => {
    if (!stage || stageKind !== "flow" || !stage.hold || !d) return;
    if (d.status !== "ready" || d.named === false) {
      if (d.status === "scouted" && !namingSince) namingSince = Date.now();
      if (namingSince && Date.now() - namingSince > _namingGraceMs) stage.goOn();
      else stage.hold("naming");
    }
    else if (d.ask && d.ask.reply) stage.hold("ask");
    else stage.goOn();
  };
  // THE WAY ON when a step gave up: the scout when the part was never measured, the naming when
  // it was. The watch goes on, so the fresh result lands where the old one would have.
  const retryFn = async (step) => { const d = await retryGeometryCheck(sessionId, step); told = ""; return d; };
  // THE LIVE LINE'S OWN "Try again": the step the check last reported, run again, and the line
  // follows the fresh check at once rather than at the next poll
  let readySeen = false, confirmedSeen = false, fullDone = false, askedOnce = "";
  // SHSTAGE-2: THE SHELL CHECK runs on its own and lands after the check: the stage is told each time its view moves
  // (and the choice settled at Proceed), and only then
  // (WORD-tmp2: the size line too - "Sizing the mesh..." lands as sizes after the check is ready)
  // (and the measurement, with the reading status: a confirm taken before the walls and hot spots landed leaves the
  // panel on "Measuring…" until the watch tells the stage they are in)
  const stageSigOf = (d) => JSON.stringify((d && d.fea && d.fea.surface) || null) + "|"
    + JSON.stringify((d && d.fea && d.fea.plan) || null) + "|"
    + JSON.stringify((d && d.fea && d.fea.measure) || null) + "|"
    + JSON.stringify((d && d.progress) || null);
  let stageSig = "";
  // after Proceed the watch goes on, quietly, only for what the open stage still waits on: a file being read as a surface, or its plan
  const awaitsAfter = () => !!stage && (stage.awaitsSurface() || (!!stage.awaitsViews && stage.awaitsViews()));
  const followStage = (d) => {
    if (!d || !stage) return;
    const sig = stageSigOf(d);
    if (sig !== stageSig) { stageSig = sig; safeUpdate(stage, d); }
  };
  // `edits` is the stage's (or the card's) one line saying what the user changed on the form. It
  // is said once the server holds the answers, before the declaration that carries them all.
  // THE STAGE SENDS THE FACTS ON BY ITSELF (viewer/geometry_stage autoGo). ON OPUS'S PARTS that is silent bookkeeping
  // (DESIGN "Chat content"): nothing is said in the chat, no mark stands, no turn is started - Opus reads the check as a
  // fact when it answers. On the routes with no Opus path (a shell, a thermal model) the confirm carries the older
  // intake's next question, said here under the working mark. `edits` is not said: the facts already stand.
  const confirmFn = async (body, edits) => {
    void edits;
    const quiet = getState.opus() || !!(body && body.amend);
    let waiting = quiet ? null : deps.pending();
    const clear = () => { if (waiting && waiting.remove) waiting.remove(); waiting = null; };
    let reply;
    try { reply = await confirmGeometryCheck(sessionId, body); } catch (e) {
      clear();
      // a refusal that does not clear by itself is a question for the user, asked once per wording - on the older
      // routes only (on Opus's parts Opus says what is missing)
      const why = (e && e.message) || "";
      if (!quiet && !getState.opus() && why && !goesOnLater(why) && why !== _refusalSaid) {
        _refusalSaid = why; deps.chat("assistant", why);
      }
      throw e;
    }
    clear();
    const next = reply.next;
    noteOwner(next);
    if (quiet || getState.opus()) return reply;
    if (!reply.amended && !saysSomething(next) && !(next && next.brief)) deps.chat("assistant", PICKUP_FAILED);
    if (next) {
      if (next.reply) deps.chat("assistant", next.reply);
      offerChoices(next.choices);
      if (next.card !== undefined) noteCard(next.card); else refreshCard(sessionId);
      deps.brief(next.brief);
      // ONE MORE MESSAGE AFTER THE REPLY (`then`): the kept plan step's count line, its own message after the card
      if (next.then && next.then.reply) {
        deps.chat("assistant", next.then.reply); offerChoices(next.then.choices); }
      // NOTE-19: the reply comes later, with the card's poll of the reading - the mark waits where it will be
      if (next.reply_later && !next.reply) deps.replyLater(deps.pending());
      // (nothing is started from here: the card's Proceed is the one start, on every route)
    }
    return reply;
  };
  for (let n = 0; n < CHECK_POLL_MAX; n++) {
    if (getState.sessionId() !== sessionId) return;
    let d = null;
    try { d = await getGeometryCheck(sessionId); } catch { /* transient; try again */ }
    const status = d && d.status;
    if (d) noteOwner(d);
    if (d) showReading(d.progress, sessionId);
    if (d && d.progress && d.progress.live) n = 0;   // at work: not idle
    if (confirmedSeen) {
      // AFTER PROCEED THE WATCH IS QUIET: no live line, only what the open stage still waits on
      followStage(d);
      if (!awaitsAfter()) return;
      await new Promise((r) => setTimeout(r, CHECK_POLL_MS));
      continue;
    }
    if (d && d.confirmed) {
      // A RELOAD AT THE PLAN STEP: the check was answered before this page was opened - the part is drawn again,
      // settled, so it is beside the plan and its faces can be picked (without it the parts model alone was drawn,
      // and a click on it could only turn it)
      if (!stage && !stageFailed && d.skin && (d.thermal || d.route)) {
        stageKind = kindOf(d);
        stage = _stage = await deps.geometryCheck(sessionId, d, confirmFn, retryFn);
        if (stage === null) stageFailed = true;
      }
      // answered, on the stage or the card, whatever the naming did afterwards
      // the part stays on the stage, settled, beside the rest of the intake (viewer/intake_view.js)
      if (stage) (stage.settle || stage.release)();
      // THE SHELL CHECK TAKES MINUTES and the user may answer in seconds: an FEA stage whose settled choice is a
      // shell is told the check as it lands, until it has all it waits on (or the run starts)
      // VIEW-2: so is one whose plan is still sizing - it goes on by itself, and the plan lands after Proceed: told it,
      // the stage puts its Sizes switch on the part (12 Dec, V2 live: the watch stopped here and the switch never came)
      if (stage && stage.awaitsSurface) { safeUpdate(stage, d); stageSig = stageSigOf(d); confirmedSeen = awaitsAfter(); }
      // THE NAMES CAN LAND AFTER THE PART WENT ON (past the naming's grace, D1): a flow screen is told the named check
      // once it is in and sends the names on as an amendment (geometry_stage update); until then the watch waits
      if (stage && stageKind === "flow" && !confirmedSeen) {
        if (d.status === "scouted" || d.named === false) { await new Promise((r) => setTimeout(r, CHECK_POLL_MS)); continue; }
        if (d.status === "ready") safeUpdate(stage, d);
      }
      if (!confirmedSeen) return;
      await new Promise((r) => setTimeout(r, CHECK_POLL_MS));
      continue;
    }
    if (stage && d && d.skin && (d.thermal || d.route) && kindOf(d) !== stageKind) {
      try { stage.release(); } catch (e) { console.warn("geometry stage: release failed", e); }
      stageKind = kindOf(d);
      stage = _stage = await deps.geometryCheck(sessionId, d, confirmFn, retryFn);
      if (stage === null) stageFailed = true;
      pace(d);
    }
    // RENDER FIRST (Areen, 10 Dec): THE PART IS DRAWN THE MOMENT IT IS MEASURED, before anything is said - no
    // question first. The chat stays open and a click on the part picks a face; the words then open the stage for
    // what they asked (the block above, on the next poll that carries the route)
    if (!stage && !stageFailed && !viewFailed && d && d.skin && !d.thermal && !d.route && !d.confirmed
        && (status === "scouted" || status === "ready")) {
      stageKind = "view";
      stage = _stage = await deps.geometryCheck(sessionId, { ...d, view: true }, confirmFn, retryFn);
      if (stage === null) viewFailed = true;
    }
    if (status === "off" || status === "unsupported" || (status === "failed" && !stage && !d.retry)) {
      if (status === "failed" && d.reason) {
        // a plain notice with the real way on (the chat), never a promise of questions that may not come (on
        // Opus's part none do)
        deps.notice.show(CHECK_UNREAD, "warn");
      }
      startSays(NOT_DRAWN);
      return;
    }
    if (status === "failed" && !stage) {
      // THE CHECK GAVE UP BEFORE THE PART WAS DRAWN - a drawing that took too long, a worker
      // that died - and can be run again. Said once per outcome, with the way on: try again, or
      // carry on in the chat, which asks what the picture would have settled. The watch goes on:
      // a retry, or a slow worker landing after all, brings the check back.
      const key = "failed|" + (d.reason || "");
      if (told !== key) {
        told = key;
        deps.notice.show("The geometry check did not finish: " + (d.reason || "it gave up")
          + ". Try again, or carry on in the chat.", "warn",
          { sticky: true, action: "Try again", onAction: () => {
            deps.notice.clear();
            retryFn(d.retry).catch((e) => deps.notice.show("Could not run the geometry check again: " + e.message, "error"));
          } });
      }
      startSays(NOT_DRAWN);
    } else if (status === "failed" && stage) {
      // the naming gave up after the stage opened: the code's labels stand, the user proceeds -
      // or runs the naming again from the stage, so the watch goes on
      safeUpdate(stage, d);
      if (!d.retry) return;
    } else if (status === "scouted") {
      // THE STAGE OPENS ONCE THE PURPOSE IS KNOWN (`route`: what the user said the mesh is for):
      // an FEA part gets its own stage, never the flow form with its stickers. A thermal model's
      // file says it all by itself, so it opens at once.
      if (d.skin && !stage && !stageFailed && (d.thermal || d.route)) {
        stageKind = kindOf(d);
        stage = _stage = await deps.geometryCheck(sessionId, d, confirmFn, retryFn);   // null: cannot draw
        if (stage === null) stageFailed = true;
        // the part is on the stage (a preview while a big file is still measured); the box stays open (INFO-ONLY)
        else pace(d);
      }
      if (stage) { safeUpdate(stage, d); pace(d); }   // the banner: waiting on the chat, the unit, or the naming
    } else if (status === "ready" && d.named !== false && (!stage || stageKind === "view") && !stageFailed
               && !(d.thermal || d.route)) {
      // NAMED BEFORE THE PURPOSE WAS SAID: the stage waits for the user's words, as it does on a scouted check. It
      // used to open here anyway - as the flow form, whatever the user then said ("fea" in the chat, 5 Dec: the
      // chat said "an FEA mesh" beside the fluid, far field and flow rows) - and the watch then stopped, so no
      // later poll could turn it into the FEA stage
      // (the part view's panel follows the check meanwhile: its size and reading status)
      if (stage && stageKind === "view") safeUpdate(stage, d);
    } else if (status === "ready" && d.named !== false) {
      // NAMED ON THE PREVIEW (a big file whose full reading is still running): the watch goes on
      // until that reading lands, and the stage is handed the check once more when it does - not
      // on every poll, which would re-draw the form under the user
      const waitingFull = !!d.named_on_preview;
      if (fullDone) {
        // THE SHELL CHECK LANDS AFTER THE CHECK IS READY (it starts with the FEA naming): the stage is told
        // only when one of the stage's views moves, never the whole check on every poll
        followStage(d);
      } else if (!readySeen || !waitingFull) {
        if (stage) safeUpdate(stage, d);
        else if (!readySeen) {
          stageKind = kindOf(d); stage = _stage = await deps.geometryCheck(sessionId, d, confirmFn, retryFn); }
        if (stage) pace(d);
      }
      // THROUGH OR AROUND, still undecided once the part is named (FLOW-4): the server asked its one question,
      // drawn here with its two buttons beside the stage; a press sets the stage's form (sendText)
      // (asked once: the watch goes on below, and the same question is never said twice)
      // (on Opus's parts Opus asks, in its own words: nothing is said here)
      if (!getState.opus() && d.ask && d.ask.reply && d.ask.reply !== askedOnce) {
        askedOnce = d.ask.reply; deps.chat("assistant", d.ask.reply); offerChoices(d.ask.choices);
      }
      readySeen = true; pace(d);
      if (!waitingFull && !fullDone) { fullDone = true; stageSig = stageSigOf(d); }
      // THE WATCH GOES ON UNTIL PROCEED. An FEA stage waits on its surface reading and its size line (dev, 7 Nov; WORD-
      // tmp2) - and any open stage can still be the wrong analysis: the user may say "fea" (or "CFD") in the chat
      // before Proceed, and only a later poll re-opens the stage as that one (above). A confirmed check ends it.
    }
    // the part could not be drawn on this page: the view says so rather than "Reading" for good
    if (stageFailed || viewFailed) startSays(NOT_DRAWN);
    await new Promise((r) => setTimeout(r, CHECK_POLL_MS));
  }
}

/* AFTER A RUN ENDS THE CONVERSATION GOES ON. The next message starts another run on the same
   geometry, with the last requirements as the proposal - the server takes it from there. The two
   common answers get a chip each so they are one click; anything typed works the same way. The
   offer is made only while this page holds the session: a deep-linked run has no conversation
   here to continue. */
const RUN_AGAIN_TEXT = "Run it again with the same requirements.";
let _offerEl = null;

export function offerNewRun() {
  clearNewRunOffer();
  const inner = $("input-inner");
  // ON OPUS'S PART NO WORDS ARE SENT IN THE USER'S NAME: Opus offers the next step on its card
  if (!getState.sessionId() || !inner || getState.opus()) return;
  const row = document.createElement("div");
  row.className = "rerun"; row.id = "rerun";
  const lead = document.createElement("span");
  lead.className = "rerun-lead"; lead.textContent = "Next:";
  const again = document.createElement("button");
  again.type = "button"; again.className = "rerun-chip"; again.id = "rerun-again";
  again.textContent = "Run again";
  again.onclick = () => sendText(RUN_AGAIN_TEXT);
  // ONE PLACE TO TYPE (14 Dec): the old second button only pointed at this box - the box itself is that
  row.append(lead, again);
  inner.parentElement.insertBefore(row, inner);
  _offerEl = row;
}

export function clearNewRunOffer() {
  if (_offerEl) { _offerEl.remove(); _offerEl = null; }
}

/* A REPLY THAT STARTS A RUN is answered by the run's box, drawn next. Its words ("accepted and queued … Job ID: …")
   are not kept in the conversation, so a reload could never draw them again: live and reloaded read the same. */
function startsRun(d) {
  // (a reply that names the run already going - a message sent during it - starts nothing: its words are said; on
  // Opus's part no reply starts one - the card's Proceed does - so its words are always said)
  return !!(d && d.done && d.job_id && !getState.opus()
    && !(String(d.job_id) === String(getState.jobId() || "") && !isTerminal()));
}

async function send() {
  const inp = $("chat-input");
  // a file still uploading: the send waits for it (its chip shows it going)
  if (chips.busy("chat")) await busy($("send-btn"), () => idle("chat"));
  // a workspace package hears that a message is going (registry.chat.beforeSend); it never sees or stops the words
  const typed = inp.value.trim();
  if (typed) wsReg.beforeSend();
  // THE ONE SEND: the words, the faces picked and the pictures attached - all of it to the AI mesh engineer
  await sendText(typed, { extra: chips.payload("chat") });
}

/* THE ONE SEND is ready when there are words, a picked face or an attached picture - a picture still going up too:
   Send pressed then waits for it (send), as Enter does, so a picture sent on its own is never a click that does
   nothing. WHILE OPUS ANSWERS the same button is Stop (Claude.ai's); Enter still sends, and the message waits its turn. */
export function syncSend() {
  const btn = $("send-btn"), inp = $("chat-input");
  if (!btn || !inp) return;
  // (Stop is Opus's: on a kept route - a shell, a thermal model - nothing of Opus's runs, so Send never becomes Stop)
  const stop = turnGoing() && getState.opus();
  btn.classList.toggle("is-stop", stop);
  btn.textContent = stop ? (_stopping ? "Stopping…" : "Stop") : "Send";
  if (stop) { btn.setAttribute("aria-label", "Stop Opus"); btn.disabled = !!_stopping; return; }
  btn.removeAttribute("aria-label");
  if (inp.disabled) { btn.disabled = true; return; }
  const p = chips.payload("chat");
  btn.disabled = !(inp.value.trim() || p.attachments.length || p.faces.length || chips.busy("chat"));
}

/* `extra`: what the message carries beside its words - the files attached and faces picked under the box
   (shell/chips.js payload); with either, the words may be empty. A button's own words carry nothing. */
async function sendText(txt, { extra = null, drawn = null } = {}) {
  const sessionId = getState.sessionId();
  if (txt && noPart()) { holdWords(txt); return; }
  // "About #7" goes with every message while it is set, a button's words too (data for Opus, never words); `extra`'s
  // own context goes instead when it names one
  const context = extra && extra.context && Object.keys(extra.context).length ? extra.context : wsReg.getContext();
  if (Object.keys(context).length) extra = { attachments: [], faces: [], ...(extra || {}), context };
  else if (extra && extra.context) { extra = { ...extra }; delete extra.context; }
  const carries = !!(extra && ((extra.attachments || []).length || (extra.faces || []).length));
  if ((!txt && !carries) || !sessionId) return;
  const closeTurn = openTurn();
  try { await sendTurn(txt, sessionId, extra, carries, drawn); } finally { closeTurn(); }
}

/* `drawn`: the bubble these words already stand in (typed before the part): they are sent, never drawn twice, and what
   is being typed now stays in the box. */
async function sendTurn(txt, sessionId, extra, carries, drawn = null) {
  const inp = $("chat-input");
  // the chips this message carries (chips.payload's own rule): only they go once it is in
  const carried = carries ? chips.items("chat").filter((i) => !i.pending && i.value != null).map((i) => i.key) : [];
  clearNewRunOffer();
  if (!drawn) { inp.value = ""; autoResize(inp); }
  // the user's bubble shows at once, with what they attached, as the conversation will show it after a reload
  const shown = carries ? { attachments: sentRows("chat"), faces: extra.faces, sid: sessionId } : null;
  const bubble = drawn || deps.chat("user", txt, shown);
  // ON OPUS'S PARTS THE BOX STAYS OPEN: the next message waits its turn (on an older route the box waits for the reply)
  const opus = getState.opus();
  if (!opus) disableInput();
  // ITS TURN'S PLACE, right under it: the mark at once when nothing else is going (and no run is building: its own block
  // says what it does); else nothing until Opus starts on it
  const building = !!(getState.jobId() && !isTerminal());
  const turn = newTurn(sessionId, { start: !building && !turnGoing() });
  ensurePush(sessionId);
  try {
    // a change on the part's panel still on its way goes first: "Proceed" then runs with it
    await flushIntake();
    const d = await sendMessage(sessionId, txt, { ...(extra || {}), cardRows: _inHand.sessionId === sessionId ? _inHand.rows : [] });
    // the chips go only once the message is in: a refused send keeps the pictures, files and faces
    if (carries) { chips.clear("chat", { keys: carried }); sayUnder("chat", ""); }
    noteOwner(d);
    if (d.engineer_reply) {
      // OPUS ANSWERS IT: its turn follows (a line said now goes above the turn's place)
      if (d.reply && !startsRun(d)) { const g = deps.chat("assistant", d.reply); if (g) turn.view.el.before(g); }
      keyTurn(turn, String(d.engineer_reply));
    } else {
      dropTurn(turn);
      if (!startsRun(d) && !d.reply_later) deps.chat("assistant", d.reply);
      offerChoices(d.choices);
      noteCard(d.card);
      // ONE MORE MESSAGE AFTER THE REPLY (`then`, an older route): the plan step's count line, after the card
      if (d.then && d.then.reply) { deps.chat("assistant", d.then.reply); offerChoices(d.then.choices); }
      if (d.reply_later) deps.replyLater(deps.pending());
    }
    deps.brief(d.brief);
    followCheckAfterWords(sessionId);
    // THE FLOW THE USER SAID (the flow-kind question's buttons): the open stage's form takes it before Proceed
    if (d.stage_flow && _stage && _stage.preset) _stage.preset(d.stage_flow);
    if (d.restage) {
      reopenStage(sessionId);
      return;
    }
    // (a message answered while ITS run goes names that run: its box is drawn already - never a second one; the box
    // stays open and says again that the run is going)
    const ofThisRun = !!(d.done && d.job_id && String(d.job_id) === String(getState.jobId() || ""));
    // ON OPUS'S PART A CHAT REPLY STARTS OR ATTACHES NO RUN (the card's Proceed is the one start, application/card_press;
    // its press attaches the run it started): the client keeps the rule even if a reply carried a run
    const older = !getState.opus();
    if (ofThisRun && !isTerminal()) holdForRun();
    else if (older && d.done && d.job_id && !ofThisRun) deps.onJobStarted(d.job_id);
    // A CHANGE ASKED HERE ON THE DELIVERED MESH (CHAT-llm13): its reply is said above; the run is a change - that mesh
    // held as "being changed", its faces ringed on the new one
    else if (older && d.change_of && d.job_id) deps.onChangeStarted(d.change_of, d.job_id, { faces: d.change_faces || [], sessionId });
    else if (!opus) enableInput();
    else syncSend();
  } catch (e) {
    dropTurn(turn);
    // A SEND REFUSED: the words go back in the box, the chips stay, the server's one line under the box - the user
    // fixes it and sends again (no bubble left for a message that was not taken; words typed before the part keep
    // theirs). The line is the box's own notice, never drawn as Opus speaking.
    if (!drawn) {
      if (bubble && bubble.remove) bubble.remove();
      if (!inp.value.trim()) { inp.value = txt; autoResize(inp); }
    }
    if (e.status !== 401) {
      sayUnder("chat", carries ? ((e && e.message) || "That was not sent. Try again.")
        : `Could not send that: ${(e && e.message) || "no answer"}. Try again.`);
    }
    enableInput();
  }
}

/* NOTE-spec17: the plan card is drawn again from the server each time the "Your model" card is read from new words or
   edited, so both say the same thing without a reload. Only before a run: a running or finished job's card stands. */
export async function planAfterModel(sessionId) {
  if (!sessionId || getState.sessionId() !== sessionId) return false;
  let h = null;
  try { h = await getChatHistory(sessionId); } catch (e) { h = null; }
  if (!h || !h.brief || h.job_id || getState.sessionId() !== sessionId) return false;
  noteCard(h.card);
  noteOwner(h);
  deps.brief(h.brief);
  return true;
}

/** AN UNFINISHED CONVERSATION, REOPENED (a reload mid-intake): the session is this page's again, the upload is
 *  done, the open step's buttons and the plan card are drawn as the history serves them, and the box is open on
 *  that step. The geometry check is watched again, so a stage still waiting on Proceed opens where it was. */
export function resumeSession(sessionId, history, { watch = true } = {}) {
  setState.sessionId(sessionId);
  const lbl = $("file-label");
  if (lbl && history && history.geometry_filename) { lbl.textContent = lbl.title = history.geometry_filename; lbl.className = "ready"; }
  const inp = $("step-file-input"); if (inp) inp.disabled = true;
  startSays("");
  clipSays();
  noteOwner(history);
  offerChoices(history && history.choices);
  _reading = null;
  noteCard(history && history.card);
  refreshCard(sessionId);              // (how the part's reading goes is the card read's, not the history's)
  if (history && history.brief) deps.brief(history.brief);
  enableInput();
  if (watch) watchGeometryCheck(sessionId);
}

/** A REPLY OPUS WAS STILL WRITING WHEN THE PAGE WAS RELOADED (chat history's engineer_reply, pkg 05 0d819a92b): the
 *  page waits for it again exactly as after a send - the mark under the last message, then the reply in its place
 *  (session 4605dd21: the poll stopped at a reload and Areen's message looked unanswered). */
export function resumeEngineerReply(sessionId, key) {
  if (!sessionId || !key || getState.sessionId() !== sessionId || _keysSeen.has(String(key))) return;
  keyTurn(newTurn(sessionId), String(key));
}

/** A FINISHED RUN'S CONVERSATION, REOPENED BY LINK (R-01): the session is this page's again, so a question or a change
 *  goes to it. Its upload is done: no second upload into it. The caller opens the box for the next word. */
export function continueSession(sessionId) {
  setState.sessionId(sessionId);
  const inp = $("step-file-input"); if (inp) inp.disabled = true;
}

/* Where the chat's own controls sit (a study's Stop, package 02): a box right before Send, laid out as if its
   children were the row's own (display: contents), so an empty one changes nothing. */
function controlsHost() {
  let host = $("chat-controls");
  const btn = $("send-btn");
  if (!host && btn) {
    host = document.createElement("div");
    host.id = "chat-controls";
    host.style.display = "contents";
    btn.insertAdjacentElement("beforebegin", host);
  }
  return host || null;
}

/** WORDS FOR THE USER TO FINISH IN THE CHAT BOX (on a part Opus owns, a screen's own question goes there - Opus reads
 *  what the user then sends, and any run it leads to waits on the card's Proceed). Nothing is sent: the box gets
 *  `text` (unless the user already typed something) and the caret, at its end. False when the box is not open. */
export function draft(text) {
  const inp = $("chat-input");
  if (!inp || inp.disabled) return false;
  if (!inp.value.trim()) inp.value = String(text || "");
  inp.focus();
  try { inp.setSelectionRange(inp.value.length, inp.value.length); } catch { /* not a text box */ }
  inp.dispatchEvent(new Event("input", { bubbles: true }));
  return true;
}

export function mountComposer() {
  // Fill the picker's advisory accept list from the backend, so what the browser OFFERS and what
  // the server ACCEPTS cannot drift. Left empty when capabilities are unavailable: the picker
  // then offers every file and the server refuses anything unsupported.
  loadIntakeFormats().then((intake) => {
    const input = $("step-file-input");
    if (input) input.setAttribute("accept", acceptAttribute(intake));
    // The same response drives the empty view's format line, so the picker's accept list and
    // the sentence a user reads can never name different formats.
    if (intake) startFormats(supportedCopy(intake), shortSupportedCopy(intake));
  });
  // several files picked together are one assembly (each part its own file)
  $("step-file-input").multiple = true;
  $("step-file-input").addEventListener("change", function () {
    uploadFiles(this.files);
    this.value = "";          // the same file can be picked again after a refusal
  });

  document.body.addEventListener("dragover", (e) => {
    e.preventDefault(); document.body.classList.add("dragover");
  });
  document.body.addEventListener("dragleave", (e) => {
    if (!e.relatedTarget) document.body.classList.remove("dragover");
  });
  document.body.addEventListener("drop", (e) => {
    e.preventDefault(); document.body.classList.remove("dragover");
    uploadFiles(e.dataTransfer.files);
  });

  // the one button: Send, or Stop while Opus answers
  $("send-btn").addEventListener("click", () => ($("send-btn").classList.contains("is-stop") ? stopTurn() : send()));
  // THE CHIP ROW under the chat box: files attached and faces picked, empty and hidden until there is one
  chips.mount("chat", $("input-inner"), { input: $("chat-input") });
  // the "About #7" chip sits above the box (empty and hidden until a build, a point or an input is clicked)
  chips.mountAbout($("input-inner"));
  // THE CHAT FOR THE WORKSPACE PACKAGES (workspace/registry.chat): their sends go the one way a typed message goes
  wsReg._bindChat({
    press: (of, tell) => pressCard(of || {}, tell || undefined),
    save: (edits) => saveCardEdits(edits),
    atWork: (rows) => atWorkOnCard(rows),
    change: () => changeForNext(),
    part: { away: () => partAway(), show: () => partBack() },
    card: () => ({ card: _card, part_reading: _reading }),
    controlsHost,
  });
  // the one Send follows the words and the chips
  $("chat-input").addEventListener("input", syncSend);
  chips.listen((name) => { if (name === "chat") syncSend(); });
  // the paper-clip, Ctrl+V of a picture and a drop on the box (shell/attach.js), for the chat box
  mountAttach();
  // a part file in the chat box after the run ended is the next part (newPartFrom); and a fresh page takes one over
  // (and before there is a part, it is the part: whatever kind it is, the server's list says if it opens)
  onPartFiles((files) => { if (!noPart()) return newPartFrom(files); uploadFiles(files); return true; });
  onPickPart(pickPart);
  onStopReading(quitReading);
  watch("sessionId", clipSays);
  watch("sessionId", followOwner);
  takeNextPart();
  $("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
  });
  $("chat-input").addEventListener("input", function () { autoResize(this); });
}
