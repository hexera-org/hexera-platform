// Responsibility: Hold one function per backend endpoint - every URL the browser knows.
// Boundaries: they return data and throw on failure; they render nothing.

/* One function per backend endpoint the UI calls.
 *
 * Every URL the browser knows lives here. Before this, `/api/v1/upload/step-file` was in
 * app.js, `/api/v1/chat/message` in app.js, `/api/v1/simulation/{id}` in two different files
 * with two different error behaviours, `/api/v1/ws/ticket` in stream.js and
 * `/api/v1/simulation/{id}/dispute` in both review.js and viewer.js - one of them bypassing
 * apiFetch entirely, so a 401 there was silent.
 *
 * These return DATA and throw on failure. They render nothing.
 */
import { apiFetch, headers, formHeaders, loadMesh, pieceOf } from "./client.js";

async function readError(r) {
  const body = await r.json().catch(() => ({ detail: r.statusText }));
  return new Error(body.detail || r.statusText);
}

/* THE DIRECT UPLOAD. A hosted deployment's front end refuses a request body over 32 MiB before the
   API sees it ("413 Request Entity Too Large"), and real CAD is often 40-500 MB. So a large file
   does not travel in a request body: the API hands out a signed PUT URL for one object, the
   browser sends the bytes straight to storage (with progress), and the API then checks what
   arrived and answers exactly what the multipart upload answers. Smaller files keep the one-request
   multipart upload they have always used. */
export const DIRECT_UPLOAD_FROM_BYTES = 20 * 1024 * 1024;

/** Upload a geometry file; resolves to {session_id, step_filename, intake_greeting}. `onProgress`
 *  hears {phase: "sending", sent, total} while a large file travels, then {phase: "checking"}. */
export async function uploadGeometry(file, { onProgress, signal } = {}) {
  if (file.size > DIRECT_UPLOAD_FROM_BYTES) return uploadGeometryDirect(file, { onProgress, signal });
  const fd = new FormData();
  fd.append("file", file);
  const r = await apiFetch("/api/v1/upload/step-file",
    { method: "POST", headers: formHeaders(), body: fd });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/* SEVERAL FILES OF ONE ASSEMBLY (each a CAD solid in the assembly's coordinates): one request, the
   first as `file` and the rest as `parts`; the server joins them into one file of several bodies.
   They travel in the request body, so together they stay under the direct upload's threshold. */
export const ASSEMBLY_UPLOAD_MAX_BYTES = DIRECT_UPLOAD_FROM_BYTES;

export async function uploadAssembly(files) {
  const fd = new FormData();
  files.forEach((f, i) => fd.append(i === 0 ? "file" : "parts", f));
  const r = await apiFetch("/api/v1/upload/step-file",
    { method: "POST", headers: formHeaders(), body: fd });
  if (!r.ok) throw await readError(r);
  return r.json();
}

export async function uploadGeometryDirect(file, { onProgress, makeRequest, signal } = {}) {
  const r = await apiFetch("/api/v1/upload/direct", {
    method: "POST", headers: headers(),
    body: JSON.stringify({ filename: file.name, size_bytes: file.size }) });
  if (!r.ok) throw await readError(r);
  const begun = await r.json();
  await putToStorage(begun, file, onProgress, { makeRequest, signal });
  if (onProgress) onProgress({ phase: "checking" });
  const f = await apiFetch(begun.finalize_url, {
    method: "POST", headers: headers(), body: JSON.stringify({ filename: file.name }) });
  if (!f.ok) throw await readError(f);
  return f.json();
}

/** Send the file to the signed URL, reporting the browser's own upload progress. NOT apiFetch:
 *  this goes to the object store, not the API, and carries no identity header - the URL is the
 *  permission. So a 403 here is an expired or refused link, never a signed-out session. */
export function putToStorage(begun, file, onProgress, { makeRequest, signal } = {}) {
  return new Promise((resolve, reject) => {
    const xhr = makeRequest ? makeRequest() : new XMLHttpRequest();
    xhr.open(begun.method || "PUT", begun.upload_url);
    for (const [k, v] of Object.entries(begun.headers || {})) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => {
      if (onProgress && e.lengthComputable) {
        onProgress({ phase: "sending", sent: e.loaded, total: e.total });
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new Error(storageRefusal(xhr.status)));
    };
    xhr.onerror = () => reject(new Error("the file could not be sent to storage. Check your "
      + "connection and try again"));
    xhr.onabort = () => reject(new Error("the upload was stopped before it finished"));
    if (signal) {
      if (signal.aborted) { reject(new Error("the upload was stopped before it finished")); return; }
      signal.addEventListener("abort", () => xhr.abort(), { once: true });
    }
    xhr.send(file);
  });
}

function storageRefusal(status) {
  if (status === 403) return "the upload link expired or was refused. Try again";
  if (status === 413) return "storage refused a file this large";
  return "storage did not accept the file (" + status + "). Try again";
}

/* WHAT A MESSAGE OR NOTE CARRIES BESIDE ITS WORDS (shell/chips.js payload): the ids of the files attached and the
   faces picked on the model, {id, label} with where on it they clicked (`point_m`) and how wide the view was there
   (`view_m`), metres in the part's own frame. A place on no face has no id: its point, and the mesh's `patch` under it.
   Sent only when there are some, so a plain message is as before. */
function carried({ attachments = [], faces = [], context = null, cardRows = null } = {}) {
  const out = {};
  if (attachments.length) out.attachments = attachments;
  if (faces.length) out.faces = faces.map(({ id, label, point_m, view_m, patch }) => ({ id: id || "", label: label || "",
    ...(point_m ? { point_m } : {}), ...(view_m ? { view_m } : {}), ...(patch ? { patch } : {}) }));
  // what the message is about ("About #7": contract workspace-v1 Context), sent only when the chip is set
  if (context && Object.keys(context).length) out.context = context;
  // the card's rows the user has changed and not saved, [] for none: theirs while Opus answers
  if (cardRows) out.card_rows = cardRows;
  return out;
}

export async function sendMessage(sessionId, content, extra = {}) {
  const r = await apiFetch("/api/v1/chat/message",
    { method: "POST", headers: headers(),
      body: JSON.stringify({ session_id: sessionId, content, ...carried(extra) }) });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** THE AI MESH ENGINEER'S ANSWER to one message of an FEA solid conversation: {status: "thinking"} while it works,
 *  then {status: "done", reply, brief, awaiting_confirmation} ("failed": its plain line, the plan still offered). */
export async function getEngineerReply(sessionId, key) {
  const r = await apiFetch(`/api/v1/chat/engineer/${sessionId}/${encodeURIComponent(key)}`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** THE SLOT ABOVE THE CHAT BOX in one read: {card, part_reading} - the live card (or null) and how the part's reading
 *  goes ({state: "running" | "done" | "failed", why, seconds} or null). */
export async function getCardState(sessionId) {
  const r = await apiFetch(`/api/v1/chat/card/${sessionId}`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  const d = await r.json();
  return { card: d.card || null, part_reading: d.part_reading || null };
}

/** THE CARD'S REPAIR CHOICE ("direct" | "repair"), saved at once. Resolves to {card}. Refused (an older revision, a
 *  locked choice): throws with the server's line, and the card as it now stands on `card`. */
export async function setCardRepair(sessionId, id, revision, choice) {
  const r = await apiFetch(`/api/v1/chat/card/${sessionId}/repair`,
    { method: "POST", headers: headers(), body: JSON.stringify({ id, revision, choice }) });
  if (r.ok) return r.json();
  const body = await r.json().catch(() => ({}));
  const d = body && body.detail;
  const err = new Error((d && d.message) || (typeof d === "string" ? d : "") || r.statusText);
  if (d && typeof d === "object" && "card" in d) err.card = d.card;
  err.status = r.status;
  throw err;
}

/** THE CARD'S SAVE (Areen, 21 Dec: Save, then Proceed): the user's edits as ops against the card's id and the revision
 *  on screen (set, add_limit, remove_limit, add_local_size, remove_local_size, tick_output, set_detail,
 *  remove_detail - application/card_form). It
 *  adds nothing to the chat and starts nothing. Resolves to {card, part_reading}: the same card at its next revision.
 *  Refused: throws with the server's line and the card as it now stands on `card`; values that can't work (422) come
 *  on `rows` as [{op, id, why}] - `id` is the form row's id, so each is said on its own row. */
export async function saveCard(sessionId, id, revision, ops) {
  const r = await apiFetch(`/api/v1/chat/card/${sessionId}/save`,
    { method: "POST", headers: headers(), body: JSON.stringify({ id, revision, ops }) });
  if (r.ok) return r.json();
  const body = await r.json().catch(() => ({}));
  const d = body && body.detail;
  const err = new Error((d && d.message) || (typeof d === "string" ? d : "") || r.statusText);
  if (d && typeof d === "object" && "card" in d) err.card = d.card;
  if (d && typeof d === "object" && Array.isArray(d.rows)) err.rows = d.rows;
  err.status = r.status;
  throw err;
}

/** The user is changing the card and has not saved yet: the server keeps their mesh machine ready, and Opus leaves the `rows` they
 *  have changed alone. Changes nothing on the card. */
export async function workingOnCard(sessionId, rows) {
  const r = await apiFetch(`/api/v1/chat/card/${sessionId}/working`, { method: "POST", headers: headers(), body: JSON.stringify({ rows }) });
  if (!r.ok) throw await readError(r);
}

/** A STARTED CARD'S CHANGE, once its run is over: the same plan waits again as a new card for the next run. Starts
 *  nothing. Resolves to {card}. Refused (the run is still going, an older card): throws with the server's line, and the
 *  card as it now stands on `card`. */
export async function changeCard(sessionId, id, revision) {
  const r = await apiFetch(`/api/v1/chat/card/${sessionId}/change`,
    { method: "POST", headers: headers(), body: JSON.stringify({ id, revision }) });
  if (r.ok) return r.json();
  const body = await r.json().catch(() => ({}));
  const d = body && body.detail;
  const err = new Error((d && d.message) || (typeof d === "string" ? d : "") || r.statusText);
  if (d && typeof d === "object" && "card" in d) err.card = d.card;
  err.status = r.status;
  throw err;
}

/** THE CARD'S PROCEED, the only request that starts anything (Areen, 18 Dec): the card's id and the revision on screen,
 *  and `noted`: its note (what it may not have) was on screen too.
 *  Resolves to {card, reply, job_id, study_id, change_of}. Refused (an older revision, something missing): throws with
 *  the server's line, and the card as it now stands on `card`. */
export async function approveCard(sessionId, id, revision, noted = false) {
  const r = await apiFetch(`/api/v1/chat/card/${sessionId}/approve`,
    { method: "POST", headers: headers(), body: JSON.stringify({ id, revision, ...(noted ? { noted } : {}) }) });
  if (r.ok) return r.json();
  const body = await r.json().catch(() => ({}));
  const d = body && body.detail;
  const err = new Error((d && d.message) || (typeof d === "string" ? d : "") || r.statusText);
  if (d && typeof d === "object" && "card" in d) err.card = d.card;
  err.status = r.status;
  throw err;
}

/** One file attached to the chat box: resolves to the stored row {id, kind: "image" | "text", name,
 *  mime, bytes, pages?, chars?, cut?, width?, height?}. Throws with the server's one plain line (too big, not a
 *  picture or a text file, a PDF with no text). */
export async function uploadAttachment(sessionId, file) {
  const fd = new FormData();
  fd.append("session_id", sessionId);
  fd.append("file", file, file.name || "pasted.png");
  const r = await apiFetch("/api/v1/chat/attachments", { method: "POST", headers: formHeaders(), body: fd });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** A stored attachment as a local object URL (a thumbnail, or the file opened full size): the route is owner-scoped,
 *  so it is fetched with the session's headers. The caller revokes the URL when the picture goes. */
export async function attachmentBlobUrl(sessionId, attachmentId) {
  const r = await apiFetch(`/api/v1/chat/attachments/${sessionId}/${attachmentId}`, { headers: formHeaders() });
  if (!r.ok) throw await readError(r);
  return URL.createObjectURL(await r.blob());
}

/** The face under a click on the settled model: {id, label, sig, highlight} or null when the click is off the part
 *  (application/face_pick). `point` and `normal` are the hit on the drawn skin, in metres. */
export async function faceAt(sessionId, point, normal) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/faces/at`,
    { method: "POST", headers: headers(), body: JSON.stringify({ point_m: point, normal }) });
  if (r.status === 404) return null;
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** The notes' reading: which parts the notes mean ({status: "none" | "waiting" | "reading" | "done", rows, unsure,
 *  parts, reply, count_line}). */
export async function getPartMatches(sessionId) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/parts`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** The checklist's model in 3D (each triangle's part), for the console to colour the parts the notes mean on. */
export async function getPartModel(sessionId) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/parts/model`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** The job's current durable facts. `throwOnError` is false for the poller, which treats a
 *  transient 5xx as normal, and true for the deep link, which must know it failed. */
export async function getJob(jobId, { throwOnError = true } = {}) {
  const r = await apiFetch(`/api/v1/simulation/${jobId}`, { headers: headers() });
  if (!r.ok) {
    if (throwOnError) throw await readError(r);
    return null;
  }
  const job = await r.json();
  // THE SERVER'S "NOW" with it (its answer's Date): the run's clock reads every server time against the server's own
  // clock, never this page's (render/stage.syncServer)
  const now = Date.parse((r.headers && r.headers.get && r.headers.get("Date")) || "");
  if (job && typeof job === "object" && now > 0) job.server_now = now;
  return job;
}

/** The intake conversation a run came out of: {session_id, messages, job_id}. Returns null when
 *  the session cannot be read - a missing transcript must not cost the run's own replay. */
export async function getChatHistory(sessionId) {
  const r = await apiFetch(`/api/v1/chat/history/${sessionId}`, { headers: headers() });
  if (!r.ok) return null;
  return r.json();
}

/** A NEW download link for one deliverable, minted now: {download_url, expires_in_seconds,
 *  size_bytes}. Asked at click time, so the link's whole life - which scales with the file's
 *  size - lies ahead of the download. Throws with `status` set when the API refuses. */
export async function downloadLink(jobId, artifactId) {
  const r = await apiFetch(`/api/v1/simulation/${jobId}/artifacts/${artifactId}/download`,
    { headers: headers() });
  if (!r.ok) {
    const err = await readError(r);
    err.status = r.status;
    throw err;
  }
  return r.json();
}

/** A short-lived, single-use WebSocket ticket, minted over authenticated HTTPS.
 *  Credentials go in HEADERS - never in a URL that a proxy or Cloud Run would log. */
export async function wsTicket(jobId) {
  try {
    const r = await apiFetch("/api/v1/ws/ticket",
      { method: "POST", headers: headers(), body: JSON.stringify({ job_id: jobId }) });
    if (!r || !r.ok) return null;
    const d = await r.json();
    return (d && d.ticket) || null;
  } catch {
    return null;
  }
}

/** A ticket for one conversation's chat pushes (api/v1/ws chat_stream): the engineer's status lines and "reply
 *  ready" the moment they happen. null when live pushes are not offered here: the page polls instead. */
export async function chatTicket(sessionId) {
  try {
    const r = await apiFetch("/api/v1/ws/chat-ticket",
      { method: "POST", headers: headers(), body: JSON.stringify({ session_id: sessionId }) });
    if (!r || !r.ok) return null;
    const d = await r.json();
    return (d && d.ticket) || null;
  } catch {
    return null;
  }
}

export function chatStreamUrl(sessionId, ticket) {
  const apiBase = globalThis.__HEXERA_API_WS_BASE_URL__;
  const urlBase = apiBase ? new URL(apiBase) : location;
  const proto = urlBase.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${urlBase.host}/api/v1/ws/chat/${sessionId}/stream?${new URLSearchParams({ ticket })}`;
}

/** The CAD face under a click on a FINISHED run's mesh: {id, label, sig, highlight} as the intake's face finder
 *  answers, null when the click is on no face, or {unavailable: true} when the part has no face map (404: an ECXML
 *  model, say) - there only a round mark can say where. `point` and `normal` are the hit in metres. */
export async function faceOnMesh(jobId, point, normal, patch = "") {
  // `patch`: the drawn patch the click hit - a shell's mid-surface (Mid_k) is resolved by it, not by distance (CHAT-llm13)
  const r = await apiFetch(`/api/v1/simulation/${jobId}/faces/at`,
    { method: "POST", headers: headers(), body: JSON.stringify({ point_m: point, normal: normal || null, ...(patch ? { patch } : {}) }) });
  if (r.status === 404) return { unavailable: true };
  if (!r.ok) throw await readError(r);
  const d = await r.json();
  return d && d.id ? d : null;
}

/** Accept a mesh against the bar the user states (POST /simulation/{id}/dispute, mode "accept", no flags): the same
 *  mesh is re-reviewed against it; answers the new job. */
export async function acceptReview(jobId, comment = "") {
  const body = { comment: String(comment).slice(0, 2000), mode: "accept" };
  const r = await apiFetch(`/api/v1/simulation/${jobId}/dispute`,
    { method: "POST", headers: headers(), body: JSON.stringify(body) });
  if (!r.ok) throw new Error((await r.text()).slice(0, 200));
  return r.json();
}

/** Stop a run the caller owns. `reason` is optional and kept with the job. Answers the job's new
 *  durable facts; a repeat on an already-cancelled run answers the same way rather than failing. */
export async function cancelJob(jobId, reason = "", atOnce = false) {
  const r = await apiFetch(`/api/v1/simulation/${jobId}/cancel`,
    { method: "POST", headers: headers(),
      body: JSON.stringify({ reason: String(reason || "").slice(0, 500), at_once: Boolean(atOnce) }) });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** The geometry check for an upload: `status` is off | none | pending | scouted | ready |
 *  unsupported | failed; a scouted or ready check carries the proposal, a ready one the picture
 *  links, a failed one its `reason` and - when a step can be run again - the `retry` step. A
 *  step whose worker died is served as failed once its time is up. Never throws on a plain
 *  "not yet" - the composer polls it. */
export async function getGeometryCheck(sessionId) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** What the user confirmed on the geometry-check picture. The reply carries the sentence the
 *  intake will read, so the conversation can show it. */
export async function confirmGeometryCheck(sessionId, body) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/confirm`,
    { method: "POST", headers: headers(), body: JSON.stringify(body) });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** A change on the picture AFTER it was confirmed (the information tab, Areen 11 Dec): the same answer sent again
 *  with `amend`, so the server replaces what it holds in place and runs no chat turn. Refused (409) once the run
 *  has started. */
export async function amendGeometryCheck(sessionId, body) {
  return confirmGeometryCheck(sessionId, { ...body, amend: true });
}

/** Stop reading the part: the check, the naming and Opus's reading end on the server. Resolves to {ok, ended}. */
export async function stopReading(sessionId) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/stop`, { method: "POST", headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** Run a step of the geometry check again - the scout when the part was never measured, the
 *  naming when it was; `step` left out runs the one the check reports. Resolves to the check as
 *  it then stands, the same shape getGeometryCheck returns. */
export async function retryGeometryCheck(sessionId, step) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/retry`,
    { method: "POST", headers: headers(), body: JSON.stringify(step ? { step } : {}) });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** The part's skin as the viewer draws it - the same structure a delivered surface has. 404
 *  when the check stored none, which the stage treats as "show the card instead". */
export async function getGeometrySkin(sessionId) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/skin`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** VIEW-1: the part's open and branching edges, its loose faces and the clean check's places, as the scout
 *  stored them (cad/edge_health) - the stage's Health view. Rejects (404) when none was stored. */
export async function getEdgeHealth(sessionId) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/edge-health`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** VIEW-3: the wall the check measured under every face, and the thin spots (application/wall_map) - the
 *  stage's Thickness view. Rejects (404) when no wall was measured. */
export async function getThickness(sessionId) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/thickness`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** VIEW-2: every face's planned element size and why, from the plan the next run would make
 *  (application/plan_sizes) - the stage's Sizes view. {pending: true} while the plan with the user's notes is being
 *  worked out (ask again). Rejects (404) when the part has no plan face by face. */
export async function getPlanSizes(sessionId) {
  const r = await apiFetch(`/api/v1/geometry/${sessionId}/check/plan-sizes`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** THE BUILD GRAPH (the pipeline canvas): what build `n` of the part really did - {build, status, live, started_at,
 *  ended_at, now?, nodes: [{id, kind, label, status, build?, tool?, started_at?, ended_at?, seconds?, skipped?, inputs?,
 *  checks?, outputs?, steps?, log?, pictures?, review?, decision?, delivered?, kept?}], edges: [{from, out, to, in,
 *  kind?}]} (application/build_graph). A field with no data is absent. While it runs (`live`), read it again on the
 *  run's pushes. Throws with `status` set when the API refuses. */
export async function getBuildGraph(sessionId, n) {
  const r = await apiFetch(`/api/v1/parts/${encodeURIComponent(sessionId)}/builds/${encodeURIComponent(n)}/graph`,
    { headers: headers() });
  if (!r.ok) {
    const err = await readError(r);
    err.status = r.status;
    throw err;
  }
  return r.json();
}

/** ONE CANVAS FOR A FAMILY OR A STUDY: {study, kind, of, nodes: [{id, kind, label, finished: {n, of}, running?,
 *  failed?, tool?, checks?: [{name, passed, of}]}], runs: [{number, status, slot?, slot_name?, try?, at?}], edges}.
 *  Throws with `status` set when the API refuses. */
export async function getStudyGraph(sessionId, studyId) {
  const r = await apiFetch(`/api/v1/parts/${encodeURIComponent(sessionId)}/studies/${encodeURIComponent(studyId)}/graph`,
    { headers: headers() });
  if (!r.ok) {
    const err = await readError(r);
    err.status = r.status;
    throw err;
  }
  return r.json();
}

/** The delivered mesh surface - the structure the viewer renders. */
export const getSurface = (jobId, share) => loadMesh(`/api/v1/simulation/${jobId}/surface`, "json", share);
/** What is inside, for Section: a solid's elements (viewer/section_volume.js reads the bytes), or a `piece` of a flow mesh's
 *  cells (viewer/flow_section.js; without one, the head of its file). */
export const getSection = (jobId, read, piece) => loadMesh(`/api/v1/simulation/${jobId}/section.bin${pieceOf(piece)}`, read);      // null while it is being made

/** Build the stream URL. Only the ticket and the cursor go in the query string. */
export function streamUrl(jobId, ticket, since) {
  const apiBase = globalThis.__HEXERA_API_WS_BASE_URL__;
  const urlBase = apiBase ? new URL(apiBase) : location;
  const proto = urlBase.protocol === "https:" ? "wss" : "ws";
  const qs = new URLSearchParams();
  qs.set("ticket", ticket);
  qs.set("since", String(since));
  return `${proto}://${urlBase.host}/api/v1/ws/${jobId}/stream?${qs}`;
}

/** A parked repair run's unsure defects, grouped and sampled: {status: open|offered|closed|none,
 *  geometry_session_id, groups, decided, open, on_card}; status none: nothing to review; on_card: its answers wait on the
 *  part's card. Throws on failure. */
export async function getReview(jobId) {
  const r = await apiFetch(`/api/v1/simulation/${jobId}/review`, { headers: headers() });
  if (!r.ok) throw await readError(r);
  return r.json();
}

/** Record one decision. `body` is {item_id | group_key, action, text?}. Answers {ok, status, data}
 *  and does not throw on a refusal: the caller words each one. */
export async function postReviewDecision(jobId, body) {
  const r = await apiFetch(`/api/v1/simulation/${jobId}/review/decision`,
    { method: "POST", headers: headers(), body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  return { ok: r.ok, status: r.status, data };
}

/** Put the answers so far on the part's one card, whose Proceed lets the run go on; nothing starts here. 410 means the
 *  repair that was approved is no longer kept; 409 that the run is no longer waiting; 503 try again. */
export async function postReviewCard(jobId) {
  const r = await apiFetch(`/api/v1/simulation/${jobId}/review/card`,
    { method: "POST", headers: headers() });
  const data = await r.json().catch(() => ({}));
  return { ok: r.ok, status: r.status, data };
}

/** A repaired job's CAD as the repair view draws it: `{original, repaired}` skins in the geometry check's own shape
 *  (patches of points and triangles, in the skin's units, with `rescaled_by`), the repaired one carrying per-point
 *  `deviation_b64` - how far each point moved, in millimetres. Answers null when the server has none (an older run,
 *  a repair that changed nothing): the view then draws the original part alone. */
export async function getRepairSurfaces(jobId) {
  const r = await apiFetch(`/api/v1/simulation/${jobId}/repair/surfaces`, { headers: headers() });
  if (!r.ok) return null;
  return r.json();
}

/** A repaired job's report as a file to save: `kind` is "html" (the page to read or print) or "json" (the same
 *  facts, for a script). Resolves to a Blob; throws when the server has none for this run. */
export async function getRepairReport(jobId, kind) {
  const r = await apiFetch(`/api/v1/simulation/${jobId}/repair/report.${kind === "json" ? "json" : "html"}`,
    { headers: headers() });
  if (!r.ok) throw new Error(`repair report ${r.status}`);
  return r.blob();
}
