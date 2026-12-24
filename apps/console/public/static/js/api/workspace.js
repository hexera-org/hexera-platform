// Responsibility: Read and write the workspace records (contract workspace-v1, spec Part 8.1): one function per
//                 endpoint - builds, build graphs, surfaces, outputs, fields, plot series, histograms, studies, versions - and the
//                 chat's stop.
// Boundaries: every call goes through the one HTTP boundary (api/client.js). Each returns the endpoint's JSON body
//             exactly as the contract's "Returns" column says (listBuilds -> {builds: [...]}, getBuild -> a Build ...).
//             A read the server cannot answer (not there yet, not this account's, offline) resolves to null, never an
//             error the page has to catch: a screen then shows its empty or error state, not a broken frame. A mesh is
//             the exception (buildSurface, buildSection, gridSurface, a colour's values): it throws why, for the page to say.
//             No other module calls fetch for workspace data. (The browser tests' demo part answers these same calls
//             from tests/ui/fixtures; nothing of it ships.)
import { apiFetch, headers, loadMesh, pieceOf } from "./client.js";
import { getBuildGraph, getStudyGraph } from "./endpoints.js";

const enc = encodeURIComponent;
const part = (sid) => `/api/v1/parts/${enc(sid)}`;

async function call(url, opts = {}) {
  try {
    const r = await apiFetch(url, { headers: headers(), ...opts });
    if (!r.ok) return null;
    return await r.json();
  } catch {
    return null;
  }
}
const post = (url, body) => call(url, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

/* builds (8.2) */
/** GET /parts/{sid}/builds -> {builds: [Build]} (summary fields: no steps, tries or pictures). */
export const listBuilds = (sid) => call(`${part(sid)}/builds`);
/** GET /parts/{sid}/builds/{n} -> Build (all fields). */
export const getBuild = (sid, n) => call(`${part(sid)}/builds/${enc(n)}`);
/** GET /parts/{sid}/builds/{which}/ready -> {meshes: [{build, name, best, count, worst, misses, meets_all}], over, says?}:
 *  the finished meshes of a run going on that can be taken now, its own best first; `over`: no build runs in it any more, as
 *  `says` tells. `which`: the build's number, or its job. */
export const readyMeshes = (sid, which) => call(`${part(sid)}/builds/${enc(which)}/ready`);
/** POST /parts/{sid}/builds/{which}/ready {build} -> the same: the user takes that mesh ("" = the best). */
export const takeMesh = (sid, which, build = "") => post(`${part(sid)}/builds/${enc(which)}/ready`, { build });
/** GET /parts/{sid}/builds/{n}/surface -> today's viewer payload plus 8.6. */
export const buildSurface = (sid, n, share) => loadMesh(`${part(sid)}/builds/${enc(n)}/surface`, "json", share);
/** GET /parts/{sid}/builds/{n}/section.bin -> the inside of its solid as `read` makes it; null while it is being made. */
export const buildSection = (sid, n, read, piece) => loadMesh(`${part(sid)}/builds/${enc(n)}/section.bin${pieceOf(piece)}`, read);
/** GET /parts/{sid}/builds/{n}/grid-surface -> the light payload (same shape, at most about 300 k faces). */
export const gridSurface = (sid, n) => loadMesh(`${part(sid)}/builds/${enc(n)}/grid-surface`);
/** GET /parts/{sid}/builds/{n}/quality[?metric=key] -> {job_id, build, metrics: [{key, label, unit, better, limit,
 *  range, family, noun, n_over, from, histogram}]}; with `metric`, also `field`: that measure's entry plus `patches`
 *  ({patch: {"<key>_b64", count}}, the heatmap's own layout), `hotspots`, `spread` and `counts`. */
export const buildQuality = (sid, n, metric = null) =>
  (metric ? loadMesh : call)(`${part(sid)}/builds/${enc(n)}/quality${metric ? `?metric=${enc(metric)}` : ""}`);
/** GET /parts/{sid}/builds/{n}/outputs -> {outputs: [Output]}. */
export const buildOutputs = (sid, n) => call(`${part(sid)}/builds/${enc(n)}/outputs`);
/** GET /parts/{sid}/builds/{n}/details[?vs=a,b] -> what the Compare panel says about one selected mesh
 *  (application/build_details): {build, status, elements?: {kind, order, count, nodes}, measures?: [{key, label, unit,
 *  n, worst?, limit?, past?, past_share?, past_side?, bins?}], size?: {min_mm, median_mm, max_mm}, time?: {seconds,
 *  steps}, mesher?: {engine, volume_mesher}, differs?: [{key, label, unit, value, others: {n: value}}] (against the
 *  builds in `vs`), verdict?: {status, words, summary, notes?, concerns?}, files?: [{kind, label, bytes, url}]}.
 *  A section with no data is absent. */
export const buildDetails = (sid, n, vs = []) => {
  const others = (vs || []).map(Number).filter((x) => Number.isInteger(x) && x > 0 && x !== Number(n));
  return call(`${part(sid)}/builds/${enc(n)}/details${others.length ? `?vs=${others.join(",")}` : ""}`);
};

/** GET /parts/{sid}/builds/{n}/graph -> BuildGraph (the pipeline canvas: endpoints.getBuildGraph); null when unread. */
export async function buildGraph(sid, n) {
  try { return await getBuildGraph(sid, n); } catch { return null; }
}
/** GET /parts/{sid}/studies/{id}/graph -> the family's or study's canvas (endpoints.getStudyGraph); null when unread. */
export async function studyGraph(sid, id) {
  try { return await getStudyGraph(sid, id); } catch { return null; }
}

/* plots (8.3) */
/** GET /parts/{sid}/fields -> {fields: [Field]}. */
export const fields = (sid) => call(`${part(sid)}/fields`);
/** POST /parts/{sid}/series, body PlotSpec -> Series. */
export const series = (sid, plotSpec) => post(`${part(sid)}/series`, plotSpec || {});
/** GET /parts/{sid}/builds/{n}/histogram?measure=... -> Histogram. */
export const histogram = (sid, n, measure = "scaled_jacobian") =>
  call(`${part(sid)}/builds/${enc(n)}/histogram?measure=${enc(measure)}`);
/** GET /parts/{sid}/builds/{n}/spreads -> Spreads: every number measured on this mesh's elements, as counts. */
export const spreads = (sid, n) => call(`${part(sid)}/builds/${enc(n)}/spreads`);

/* studies (8.4) */
/** GET /parts/{sid}/studies -> {studies: [Study]}. */
export const listStudies = (sid) => call(`${part(sid)}/studies`);
/** GET /parts/{sid}/studies/{id} -> Study with rounds and workers. */
export const getStudy = (sid, id) => call(`${part(sid)}/studies/${enc(id)}`);
/** POST /parts/{sid}/studies/{id}/stop -> {ok: true}. */
export const stopStudy = (sid, id) => post(`${part(sid)}/studies/${enc(id)}/stop`);

/* versions (8.5) */
/** GET /parts/{sid}/versions -> {versions: [Version]}. */
export const listVersions = (sid) => call(`${part(sid)}/versions`);
/** GET /versions/{id} -> Version. */
export const getVersion = (id) => call(`/api/v1/versions/${enc(id)}`);
/** GET /versions/{id}/diff?from={fromId} -> VersionDiff. */
export const versionDiff = (id, fromId) => call(`/api/v1/versions/${enc(id)}/diff?from=${enc(fromId)}`);
/** GET /versions/{id}/bundle -> {url, bytes} (a fresh signed link). */
export const versionBundle = (id) => call(`/api/v1/versions/${enc(id)}/bundle`);
/** DELETE /versions/{id} -> {ok: true} (soft delete). */
export const deleteVersion = (id) => call(`/api/v1/versions/${enc(id)}`, { method: "DELETE" });

/* the chat */
/** POST /chat/engineer/{sid}/stop -> {ok: true}: stops the running talk turn between Opus calls. */
export const stopTurn = (sid) => post(`/api/v1/chat/engineer/${enc(sid)}/stop`);
