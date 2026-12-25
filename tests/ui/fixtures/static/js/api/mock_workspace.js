// Responsibility: Stand in for the workspace API (contract workspace-v1) when the browser tests open the page with
//                 ?mock=1: a demo part, so every workspace screen is tested without a server's records.
// Owns: the seed (the contract's own examples, read from api/mock_data/*.json - copies of tests/fixtures/workspace/,
//       kept equal by tests/ui/test_ws_frame_seam.py), a demo part built from them, and the fetch shim that answers
//       the contract's paths with that part.
// Boundaries: A TEST FIXTURE (tests/ui/fixtures/static, served by tests/ui/conftest.py at the page's own /static/js
//             paths; nothing of it ships). Switched on only by ?mock=1 (or install() from a test). It answers only the
//             paths below and passes every other request through; the screens call the same URLs with or without it.
//             `ready` resolves once the shim is in (at once without ?mock=1): mock_boot.js waits for it before the
//             page's own modules load.

/* THE SEED: one entry per example file of the contract (Part 8), word for word. Everything else here (the demo part's
   other builds, its study, its versions) is made FROM these shapes, never in a shape of its own. A UI test can hand in
   its own seed as window.__WS_SEED__ before this module loads. */
export const SEED_FILES = ["build", "build_graph", "builds", "check", "context", "field", "histogram", "history_message",
  "output", "plot_spec", "push_card", "push_card_compare", "push_card_round", "push_study", "push_view",
  "push_view_plot", "push_worker", "round", "series", "study", "study_graph", "version",
  "version_diff", "viewer_additions", "worker"];

/** The seed read from mock_data/: {build, check, fields, ...} (field.json is `fields`, a list). */
export async function loadSeed() {
  const out = {};
  await Promise.all(SEED_FILES.map(async (name) => {
    const r = await fetch(new URL(`./mock_data/${name}.json`, import.meta.url));
    if (!r.ok) throw new Error(`mock seed ${name}: ${r.status}`);
    out[name === "field" ? "fields" : name] = await r.json();
  }));
  return out;
}
export let SEED = null;

/** The demo part's conversation id and the page's switch. */
export const MOCK_SESSION = "mock-wing";
export const MOCK_FILE = "wing_v3.step";
/** A file's display name, as the server titles a project ("wing_v3.step" -> "Wing v3"). */
const MOCK_TITLE = (file) => {
  const base = String(file || "").replace(/\.[a-z0-9_]+$/i, "").replace(/[_-]+/g, " ").trim();
  return base ? base.charAt(0).toUpperCase() + base.slice(1) : "Untitled project";
};
export function mockOn() {
  try { return new URLSearchParams(globalThis.location.search).get("mock") === "1"; } catch { return false; }
}

/* ---------------------------------------------------------------- the demo part, made from the seed */

const clone = (x) => JSON.parse(JSON.stringify(x));
const STEP_NAMES = ["Getting the machine ready", "Meshing the surface", "Filling the volume", "Boundary layers",
                    "Improving the elements"];
/* the product's status words, all seven (application/build_ledger_record.STATUS_WORDS) */
export const STATUS_WORDS = { building: "Building", passed: "Passed", notes: "Delivered with notes",
                              concerns: "Delivered with concerns", not_reviewed: "Delivered, not reviewed",
                              not_delivered: "Not delivered", stopped: "Stopped" };

/* Every field a plot can use: the seed's two, and the rest of the build's facts in the same shape. */
function fieldsFrom(seed) {
  const have = new Map(seed.fields.map((f) => [f.key, f]));
  const more = [
    ["growth", "Growth", "", "setting"], ["layers", "Layers", "", "setting"],
    ["first_layer_mm", "First layer", "mm", "setting"],
    ["cells", "Cells", "", "measure", "low"], ["nodes", "Nodes", "", "measure", "low"],
    ["under_floor", "Cells under the floor", "", "measure", "low"],
    ["size_min_mm", "Smallest size", "mm", "measure"], ["size_median_mm", "Median size", "mm", "measure"],
    ["size_max_mm", "Largest size", "mm", "measure"],
    ["layer_cover_pct", "Layer cover", "%", "measure", "high"],
    ["y_plus_est_max", "Largest y+ estimate", "", "measure", "low"],
    ["cad_gap_max_mm", "Distance to CAD", "mm", "measure", "low"],
    ["cells_across_min", "Fewest cells across", "", "measure", "high"],
  ];
  for (const [key, label, unit, kind, better] of more)
    if (!have.has(key)) have.set(key, better ? { key, label, unit, kind, better } : { key, label, unit, kind });
  return [...have.values()];
}

/* The numbers a build of these settings measures: a smooth made-up law, so plots of the demo read like a study. */
function factsFor(base, growth, seed, jitter = 0) {
  const f = clone(seed.build.facts);
  const cells = Math.round(3400000 * Math.pow(4 / base, 2.1) * Math.pow(1.2 / growth, 1.3) / 1000) * 1000;
  // worst shape peaks near base 4 mm, growth 1.2 (the study's best), falling off either side
  const ws = 0.23 - 0.018 * Math.pow(base - 4, 2) - 1.6 * Math.pow(growth - 1.2, 2) + jitter;
  Object.assign(f, {
    base_size_mm: base, growth, cells, nodes: Math.round(cells * 1.062),
    worst_shape: Math.round(Math.max(0.02, ws) * 100) / 100,
    under_floor: ws < 0.1 ? Math.round((0.1 - ws) * 900) : 0,
    size_min_mm: Math.round(base * 0.1 * 100) / 100, size_median_mm: Math.round(base * 0.78 * 10) / 10,
    size_max_mm: Math.round(base * 9.5), layer_cover_pct: Math.round((98.6 - Math.abs(growth - 1.18) * 30) * 10) / 10,
    y_plus_est_max: Math.round((0.75 + (growth - 1.1) * 1.4) * 100) / 100,
    cells_across_min: Math.max(1, Math.round(12 / base)),
  });
  return f;
}

function checksFor(f, seed) {
  const one = (name, field, op, limit, measure = null) => {
    const value = f[field];
    const ok = op === "<=" ? value <= limit : value >= limit;
    return { ...clone(seed.check), name, field, op, limit, value, result: ok ? "passed" : "failed", measure };
  };
  return [one("Worst shape", "worst_shape", ">=", 0.1, "scaled_jacobian"), one("Cells", "cells", "<=", 20000000),
          one("Layer cover on walls", "layer_cover_pct", ">=", 95, "layers"),
          one("y+ estimate on the wing", "y_plus_est_max", "<=", 1.0, "y_plus_est"),
          one("Distance to CAD", "cad_gap_max_mm", "<=", 0.05, "cad_gap_mm")];
}

const iso = (ms) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");

/** The demo part: 18 builds (two of the user's, a send-back, a failed try, and a study of two rounds), its study, and
 *  three versions - each record in exactly the seed's shape. Times are laid out back from `now`. */
export function demoPart(seed, now = Date.now()) {
  const builds = [];
  const H = 3600e3, M = 60e3;
  const add = (number, o) => {
    const b = clone(seed.build);
    const f = factsFor(o.base, o.growth, seed, o.jitter || 0);
    const start = now - o.ago;
    const steps = STEP_NAMES.map((name, i) => ({
      name, seconds: Math.round(seed.build.steps[i].seconds * (f.cells / 3400000) ** 0.6),
      reused: !!(o.reused && i < 1) }));
    Object.assign(b, {
      number, id: `b_mock_${number}`, job_id: `mockjob-${number}`, parent: o.parent || null,
      study_id: o.study ? seed.study.id : null, round: o.round || null, version: o.version || null,
      status: o.status, status_words: STATUS_WORDS[o.status], engine: "hexcore",
      engine_words: "Hex core (wall layers + cube core)",
      started_by: o.study ? "opus" : "user", worker_mode: o.study ? seed.study.worker_mode : null,
      started_at: iso(start), facts: f, checks: checksFor(f, seed),
      tries: o.tries || [{ id: "b1", kept: true, why: "first build met every limit" }],
      pictures: [{ url: "", caption: "Flap root, coloured by shape" }, { url: "", caption: "Trailing edge, layers" }],
    });
    if (o.status === "building") {
      const at = o.step || 1;
      b.steps = steps.slice(0, at);
      b.steps[at - 1] = { ...b.steps[at - 1], seconds: null };
      b.ended_at = null; b.seconds = null; b.summary = "";
      for (const k of Object.keys(b.facts))
        if (!["base_size_mm", "growth", "layers", "first_layer_mm"].includes(k)) delete b.facts[k];
      b.checks = []; b.fails = 0; b.tries = []; b.pictures = [];
    } else {
      b.steps = steps;
      b.seconds = steps.reduce((s, x) => s + x.seconds, 0);
      b.ended_at = iso(start + b.seconds * 1000);
      if (o.status === "not_delivered") {
        b.checks = b.checks.map((c) => (c.field === "layer_cover_pct" ? { ...c, value: 81.0, result: "failed" } : c));
        b.facts.layer_cover_pct = 81.0;
      }
      b.fails = b.checks.filter((c) => c.result === "failed").length;
      b.summary = o.status === "not_delivered"
        ? "Not delivered: layers collapsed at the trailing edge."
        : `${STATUS_WORDS[o.status]} at ${(f.cells / 1e6).toFixed(1)} M cells; worst shape ${f.worst_shape.toFixed(2)}.`;
    }
    builds.push(b);
    return b;
  };
  add(1, { base: 6, growth: 1.25, status: "passed", ago: 30 * H, version: "Wing v1.0" });
  add(2, { base: 5, growth: 1.25, status: "notes", ago: 26 * H });
  add(3, { base: 5, growth: 1.2, status: "passed", ago: 22 * H, parent: 2, version: "Wing v1.1", reused: true,
           tries: [{ id: "b1", kept: false, why: "a fold at the flap root" }, { id: "b2", kept: true, why: "best worst shape" },
                   { id: "b3", kept: false, why: "more cells, no better shape" }] });
  add(4, { base: 2.5, growth: 1.3, status: "not_delivered", ago: 5 * H });
  // the study's first round: a map of 8 over base 2-8 mm and growth 1.1-1.3
  const map = [[2, 1.3], [3, 1.1], [4, 1.25], [5, 1.15], [6, 1.3], [7, 1.1], [8, 1.2], [3.5, 1.2]];
  map.forEach(([base, growth], i) => add(5 + i, { base, growth, study: true, round: 1, ago: 2 * H - i * 2 * M,
    status: base <= 2 ? "not_delivered" : (growth >= 1.3 ? "notes" : "passed"), jitter: i === 4 ? -0.01 : 0 }));
  // round 2, near the best: the seed's own build is #14
  add(13, { base: 3.5, growth: 1.18, study: true, round: 2, ago: 12 * M, status: "building", step: 3 });
  const b14 = add(14, { base: 4, growth: 1.2, study: true, round: 2, ago: 11.5 * M, status: "passed", version: "Wing v1.2" });
  Object.assign(b14, clone(seed.build), { started_at: iso(now - 11.5 * M), ended_at: iso(now - 11.5 * M + 689e3),
                                          job_id: "mockjob-14", id: "b_mock_14", checks: checksFor(seed.build.facts, seed),
                                          pictures: [{ url: "", caption: "Flap root, coloured by shape" }] });
  add(15, { base: 4.5, growth: 1.22, study: true, round: 2, ago: 11 * M, status: "building", step: 4 });
  add(16, { base: 3, growth: 1.15, study: true, round: 2, ago: 10 * M, status: "not_delivered" });
  add(17, { base: 4.2, growth: 1.16, study: true, round: 2, ago: 2 * M, status: "building", step: 2 });
  add(18, { base: 4.5, growth: 1.19, study: true, round: 2, ago: 9 * M, status: "passed", jitter: -0.02 });

  const worker = (b) => {
    const w = clone(seed.worker);
    const done = b.status !== "building";
    const at = done ? 5 : b.steps.length;
    Object.assign(w, {
      build: b.number, state: done ? (b.status === "not_delivered" ? "failed" : "done") : "working",
      doing: done ? "" : (b.number === 15 ? seed.worker.doing : STEP_NAMES[at - 1]), step: at, of: 5,
      status: done ? b.status : null, since: b.started_at,
      numbers: done && b.status !== "not_delivered"
        ? Object.fromEntries(seed.study.card_numbers.map((k) => [k, b.facts[k]])) : {} });
    return w;
  };
  const inStudy = builds.filter((b) => b.study_id);
  const study = clone(seed.study);
  study.rounds = [1, 2].map((n) => ({ ...clone(seed.round), n,
    why: n === 1 ? "A map of 8 over base 2-8 mm and growth 1.1-1.3." : seed.round.why,
    workers: inStudy.filter((b) => b.round === n).map(worker) }));
  study.budget = { ...study.budget, used: inStudy.length };
  study.started_at = iso(now - 2 * H - M);

  const versions = [
    { ...clone(seed.version), id: "v_mock_10", number: "1.0", latest: false, build: 1, follows: null,
      note: "First mesh: base 6 mm, growth 1.25.",
      key_numbers: { cells: builds[0].facts.cells, worst_shape: builds[0].facts.worst_shape }, created_at: iso(now - 29 * H) },
    { ...clone(seed.version), id: "v_mock_11", number: "1.1", latest: false, build: 3, follows: "v_mock_10",
      note: "Flap root fixed: base 5 mm, growth 1.2.",
      key_numbers: { cells: builds[2].facts.cells, worst_shape: builds[2].facts.worst_shape }, created_at: iso(now - 21 * H) },
    { ...clone(seed.version), id: "v_mock_12", follows: "v_mock_11", created_at: iso(now - 8 * M) },
  ];
  return { session: MOCK_SESSION, part: "Wing", file: MOCK_FILE, builds, study, versions, fields: fieldsFrom(seed) };
}

/* ---------------------------------------------------------------- answers in the contract's shapes */

export function summaryOf(b) {
  const s = clone(b);
  ["steps", "tries", "pictures"].forEach((k) => delete s[k]);
  return s;
}

export function outputsOf(b, seed) {
  if (b.status === "building") return [];
  const mb = Math.round((b.facts.cells || 3400000) * 53);
  const o = (kind, label, bytes) => ({ ...clone(seed.output), kind, label, bytes, url: `#mock-${b.number}-${kind}` });
  const tail = [o("report", "Mesh report", 1400000), o("settings", "Settings", 6000), o("log", "Log", 220000)];
  if (b.status === "not_delivered") return tail;
  return [o("mesh", "Fluent .msh", mb), o("mesh", "OpenFOAM case", Math.round(mb * 1.2)),
          o("bundle", "Everything", Math.round(mb * 1.25)), o("report", "Mesh report", 1400000),
          o("report", "Sign-off", 300000), o("pictures", "6 pictures", 4200000), o("settings", "Settings", 6000),
          o("log", "Log", 220000)];
}

/** POST /parts/{sid}/series: the points of a plot spec, from the builds' facts and checks. */
export function seriesOf(part, spec) {
  const pick = spec.builds && spec.builds.length ? part.builds.filter((b) => spec.builds.includes(b.number)) : part.builds;
  const points = pick.filter((b) => spec.x in b.facts && spec.y in b.facts).map((b) => ({
    build: b.number, x: b.facts[spec.x], y: b.facts[spec.y],
    c: spec.colour_by && spec.colour_by in b.facts ? b.facts[spec.colour_by] : null,
    line: spec.lines_by && spec.lines_by in b.facts ? b.facts[spec.lines_by] : null,
    fails: (b.checks || []).filter((c) => c.result === "failed").map((c) => c.name),
  }));
  const limits = spec.checks ? part.study.limits.concat([{ field: "worst_shape", op: ">=", value: 0.1 }])
    .filter((l) => l.field === spec.y || l.field === spec.x)
    .map((l) => ({ field: l.field, op: l.op, value: l.value, label: `limit ${l.value}` })) : [];
  const same = new Map();
  points.forEach((p) => { const k = JSON.stringify([p.x, p.c]); if (!same.has(k)) same.set(k, []); same.get(k).push(p); });
  const spread = [...same.values()].filter((ps) => ps.length > 1)
    .map((ps) => ({ x: ps[0].x, y_min: Math.min(...ps.map((p) => p.y)), y_max: Math.max(...ps.map((p) => p.y)), n: ps.length }));
  const out = { points, limits };
  if (spread.length) out.spread = spread;
  return out;
}

/** GET .../histogram: ten bins over 0..1, none below the build's worst shape. */
export function histogramOf(b, measure = "scaled_jacobian") {
  const n = b.facts.cells || 0, worst = b.facts.worst_shape || 0, limit = 0.1;
  const w = [0, 0.002, 0.01, 0.03, 0.07, 0.12, 0.18, 0.22, 0.21, 0.16];
  const bins = [];
  let left = n;
  for (let i = 0; i < 10; i++) {
    const from = i / 10, to = (i + 1) / 10;
    let count = to <= worst ? 0 : Math.round(n * w[i]);
    if (i === 9) count = Math.max(0, left);
    left -= count;
    bins.push({ from, to, count, band: to <= limit ? "past" : from < limit / 0.8 ? "near" : "ok" });
  }
  return { measure, limit, n, bins };
}

/** GET .../spreads: what the demo mesh's elements measure, as counts (bell-shaped around the build's own numbers). */
export function spreadsOf(b) {
  const n = b.facts.cells || 0;
  if (!n) return { build: b.number, default: null, measures: [], note: "This build has no mesh to plot." };
  const bars = (edges, mid, width, log) => {
    const at = (v) => (log ? Math.log(v) : v);
    const w = edges.slice(1).map((to, i) => Math.exp(-(((at(edges[i]) + at(to)) / 2 - at(mid)) ** 2) / (2 * width * width)));
    const sum = w.reduce((s, x) => s + x, 0) || 1;
    return w.map((x, i) => ({ from: edges[i], to: edges[i + 1], count: Math.round(n * x / sum), past: 0, band: "ok" }));
  };
  const steps = (a, z, d) => Array.from({ length: Math.round((z - a) / d) + 1 }, (_, i) => Number((a + i * d).toFixed(6)));
  const tens = (a, z, per) => {
    const i0 = Math.floor(Math.log10(a) * per), i1 = Math.ceil(Math.log10(z) * per);
    return Array.from({ length: i1 - i0 + 1 }, (_, i) => Number((10 ** ((i0 + i) / per)).toPrecision(6)));
  };
  const bad = Math.max(0, Math.min(1, (0.3 - (b.facts.worst_shape || 0.2)) / 0.25));
  const one = (measure, label, unit, limit, scale, bins, drawn) => {
    bins.forEach((x) => { if (limit !== null && x.from >= limit) { x.past = x.count; x.band = x.count ? "past" : "ok"; } });
    return { measure, label, unit, noun: "cell", where: "whole", limit, n: bins.reduce((s, x) => s + x.count, 0),
             past: bins.reduce((s, x) => s + x.past, 0), scale, held_low: false, held_high: false, drawn, bins };
  };
  const mid = b.facts.size_median_mm || b.facts.base_size_mm || 4;
  const lo = b.facts.size_min_mm || mid / 8, hi = b.facts.size_max_mm || mid * 10;
  return { build: b.number, default: "non_ortho", note: "", measures: [
    one("non_ortho", "Non-orthogonality", "\u00b0", 70, "linear", bars(steps(0, 80, 5), 14 + 14 * bad, 11 + 4 * bad), true),
    one("skewness", "Skewness", "", 4, "linear", bars(steps(0, 4, 0.25), 0.5 + 0.4 * bad, 0.45 + 0.2 * bad), true),
    one("size", "Cell size", "mm", null, "log", bars(tens(lo, hi, 10), mid, 0.7, true), false),
    one("size_step", "Growth between neighbours", "", null, "linear", bars(steps(1, 2, 0.1), b.facts.growth || 1.2, 0.12), false),
  ] };
}

/* the ledger's settings (application/build_ledger_data.FIELDS, kind "setting"), in its order, with their words */
const SETTINGS = [["base_size_mm", "Base size", "mm"], ["growth", "Growth", ""], ["layers", "Layers", ""],
  ["first_layer_mm", "First layer", "mm"], ["layer_growth", "Layer growth", ""], ["layer_total_mm", "Layer total height", "mm"],
  ["count_target", "Count aimed at", ""], ["element_kind", "Element kind", ""], ["element_order", "Element order", ""],
  ["volume_mesher", "Volume mesher", ""], ["local_sizes", "Local sizes", ""]];
/* the worst value of a demo measure, from the build's own facts (the server reads it from the measure's range) */
const WORST = { non_ortho: "max_non_ortho", skewness: "max_skewness" };

/* Opus's review notes as the job's final_result stores them (not on the ledger row): #14 is the one demo build with them */
const REVIEW_NOTES = { 14: ["The one to keep: the worst shape, 0.23, sits at the flap root, and at 3.4 M cells it is well under the 20 M budget."] };

/** GET .../details?vs=: the Compare panel's record of one mesh (application/build_details), from the demo build's
 *  facts, spreads and outputs, against the builds in `vs`. A section with no data is left out, as the server does. */
export function detailsOf(part, b, vs, seed) {
  const f = b.facts || {}, put = (o, k, v) => {
    if (v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)
        || (typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length)) return;
    o[k] = v;
  };
  const out = { build: b.number };
  put(out, "status", b.status);
  const el = {};
  put(el, "kind", f.element_kind); put(el, "order", f.element_order); put(el, "count", f.cells); put(el, "nodes", f.nodes);
  put(out, "elements", el);
  if (b.status !== "building") {
    put(out, "measures", spreadsOf(b).measures.filter((m) => m.n > 0).map((m) => {
      const r = { key: m.measure, label: m.label, unit: m.unit, n: m.n };
      put(r, "worst", WORST[m.measure] ? f[WORST[m.measure]] : null);
      if (m.limit !== null) Object.assign(r, { limit: m.limit, past: m.past, past_share: m.past / m.n, past_side: "above" });
      put(r, "bins", m.bins.map((x) => ({ from: x.from, to: x.to, count: x.count, past: x.past })));
      return r;
    }));
  }
  const size = {};
  put(size, "min_mm", f.size_min_mm); put(size, "median_mm", f.size_median_mm); put(size, "max_mm", f.size_max_mm);
  put(out, "size", size);
  const time = {};
  put(time, "seconds", b.seconds);
  put(time, "steps", (b.steps || []).filter((x) => x.name && Number.isFinite(x.seconds)).map((x) => ({ name: x.name, seconds: x.seconds })));
  put(out, "time", time);
  const mesher = {};
  put(mesher, "engine", b.engine_words); put(mesher, "volume_mesher", f.volume_mesher);
  put(out, "mesher", mesher);
  const others = part.builds.filter((x) => vs.includes(x.number) && x.number !== b.number);
  if (others.length) {
    put(out, "differs", SETTINGS.flatMap(([key, label, unit]) => {
      if (f[key] === undefined || f[key] === null) return [];
      const theirs = others.filter((o) => o.facts && o.facts[key] !== undefined && o.facts[key] !== null);
      if (!theirs.length || theirs.every((o) => JSON.stringify(o.facts[key]) === JSON.stringify(f[key]))) return [];
      return [{ key, label, unit, value: f[key], others: Object.fromEntries(theirs.map((o) => [String(o.number), o.facts[key]])) }];
    }));
  }
  const verdict = {};
  put(verdict, "status", b.status); put(verdict, "words", b.status_words); put(verdict, "summary", b.summary);
  // the review's own notes and open points as the job stored them (final_result), only where the demo build has them
  put(verdict, "notes", REVIEW_NOTES[b.number]);
  put(out, "verdict", verdict);
  put(out, "files", outputsOf(b, seed).filter((o) => o.url).map((o) => ({ kind: o.kind, label: o.label, bytes: o.bytes, url: o.url })));
  return out;
}

export function diffOf(part, v, from) {
  const a = part.builds.find((b) => b.number === from.build), z = part.builds.find((b) => b.number === v.build);
  const settings = [], numbers = [];
  for (const f of part.fields) {
    const o = a && a.facts[f.key], n = z && z.facts[f.key];
    if (o === undefined || n === undefined || o === n) continue;
    if (f.kind === "setting") settings.push({ field: f.key, old: o, new: n });
    else if (["cells", "worst_shape", "layer_cover_pct"].includes(f.key)) numbers.push({ field: f.key, old: o, new: n });
  }
  return { from: from.number, to: v.number, settings, numbers };
}

/* ---------------------------------------------------------------- the demo mesh (a wing and its flap) */

function b64(typed) {
  const u = new Uint8Array(typed.buffer, typed.byteOffset, typed.byteLength);
  let s = "";
  for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
  return btoa(s);
}
const naca = (x, t) => 5 * t * (0.2969 * Math.sqrt(x) - 0.1260 * x - 0.3516 * x * x + 0.2843 * x ** 3 - 0.1036 * x ** 4);

/* One lifting surface as quads around its section and along its span, closed with a fan at each end. */
function surfacePatch({ x0, chord, y0, y1, z0, t, nx, ny, tilt = 0, sweep = 0 }) {
  const ring = [];
  for (let i = 0; i <= nx; i++) { const x = 0.5 * (1 - Math.cos(Math.PI * i / nx)); ring.push([x, -naca(x, t)]); }
  for (let i = nx - 1; i > 0; i--) { const x = 0.5 * (1 - Math.cos(Math.PI * i / nx)); ring.push([x, naca(x, t)]); }
  const R = ring.length, pts = [];
  const place = (u, v, y) => {
    const s = (y - y0) / ((y1 - y0) || 1), c = chord * (1 - 0.35 * s);
    const x = u * c, z = v * c, ct = Math.cos(tilt), st = Math.sin(tilt);
    return [x0 + sweep * s + x * ct + z * st, y, z0 - x * st + z * ct];
  };
  for (let j = 0; j <= ny; j++) { const y = y0 + (y1 - y0) * j / ny; for (const [u, v] of ring) pts.push(...place(u, v, y)); }
  const polys = [];
  for (let j = 0; j < ny; j++) for (let i = 0; i < R; i++) {
    const a = j * R + i, b = j * R + (i + 1) % R;
    polys.push(4, a, b, b + R, a + R);
  }
  for (const [j, flip] of [[0, true], [ny, false]]) {
    let cx = 0, cz = 0;
    for (let i = 0; i < R; i++) { cx += pts[(j * R + i) * 3]; cz += pts[(j * R + i) * 3 + 2]; }
    const c = pts.length / 3; pts.push(cx / R, pts[j * R * 3 + 1], cz / R);
    for (let i = 0; i < R; i++) { const a = j * R + i, b = j * R + (i + 1) % R; polys.push(3, ...(flip ? [c, b, a] : [c, a, b])); }
  }
  return { pts: new Float32Array(pts), polys: new Uint32Array(polys) };
}

/* Each face's numbers: calm over most of the surface, worse toward a hot spot at the flap root, scaled by how good the
   build is (its worst shape). */
function faceFields(patch, hot, badness) {
  const { pts, polys } = patch;
  const no = [], sk = [], ar = [];
  for (let o = 0; o < polys.length; o += polys[o] + 1) {
    const n = polys[o]; let cx = 0, cy = 0, cz = 0; const v = [];
    for (let j = 1; j <= n; j++) { const p = polys[o + j] * 3; cx += pts[p]; cy += pts[p + 1]; cz += pts[p + 2]; v.push(p); }
    cx /= n; cy /= n; cz /= n;
    const d = Math.hypot(cx - hot[0], cy - hot[1], cz - hot[2]);
    const near = Math.exp(-(d * d) / (2 * 70 * 70));
    const e = v.map((p, k) => { const q = v[(k + 1) % n];
      return Math.hypot(pts[p] - pts[q], pts[p + 1] - pts[q + 1], pts[p + 2] - pts[q + 2]); });
    const ratio = Math.max(...e) / Math.max(1e-6, Math.min(...e));
    const wob = 0.5 + 0.5 * Math.sin(cx * 0.07 + cy * 0.05);
    no.push(6 + 14 * wob + (30 + 60 * badness) * near);
    sk.push(0.2 + 0.6 * wob + (1.2 + 3.6 * badness) * near);
    ar.push(Math.min(900, ratio * (1 + 2 * near)));
  }
  return { non_ortho: new Float32Array(no), skewness: new Float32Array(sk), aspect_ratio: new Float32Array(ar) };
}

/** GET .../builds/{n}/surface for a demo build: today's viewer payload, a wing and its flap meshed at the build's base
 *  size (a finer base gives smaller faces). `grid`: the light payload, fewer faces. */
export function surfaceOf(b, { grid = false } = {}) {
  const base = (b.facts && b.facts.base_size_mm) || 4;
  const k = grid ? 0.6 : 1;
  const nx = Math.max(12, Math.min(90, Math.round(44 * 4 / base * k)));
  const ny = Math.max(8, Math.min(70, Math.round(30 * 4 / base * k)));
  const wing = surfacePatch({ x0: 0, chord: 320, y0: 0, y1: 1100, z0: 0, t: 0.12, nx, ny, sweep: 160 });
  const flap = surfacePatch({ x0: 330, chord: 110, y0: 60, y1: 760, z0: -14, t: 0.10, nx: Math.max(8, nx >> 1),
                              ny: Math.max(6, Math.round(ny * 0.65)), tilt: 0.26, sweep: 102 });
  const badness = Math.max(0, Math.min(1, (0.3 - ((b.facts && b.facts.worst_shape) || 0.2)) / 0.25));
  const hot = [340, 70, -20];
  const patches = [], qp = {};
  const all = { non_ortho: [], skewness: [], aspect_ratio: [] };
  for (const [name, p] of [["Wing", wing], ["Flap", flap]]) {
    let faces = 0; for (let o = 0; o < p.polys.length; o += p.polys[o] + 1) faces++;
    patches.push({ name, type: "wall", points_b64: b64(p.pts), polys_b64: b64(p.polys), face_count: faces });
    const q = faceFields(p, hot, badness);
    qp[name] = { non_ortho_b64: b64(q.non_ortho), skewness_b64: b64(q.skewness), aspect_ratio_b64: b64(q.aspect_ratio),
                 count: faces };
    for (const m of Object.keys(all)) all[m].push(...q[m]);
  }
  const mx = (a) => a.reduce((m, v) => (v > m ? v : m), 0);
  const over = (a, lim) => a.filter((v) => v > lim).length;
  const metrics = {
    non_ortho: { label: "non-orthogonality", unit: "°", limit: 70, max: mx(all.non_ortho),
                 n_over: over(all.non_ortho, 70), n_faces: all.non_ortho.length },
    skewness: { label: "skewness", unit: "", limit: 4, boundary_limit: 20, max: mx(all.skewness),
                n_over: over(all.skewness, 4), n_faces: all.skewness.length },
    aspect_ratio: { label: "aspect ratio", unit: "", limit: 1000, floor: 1.0, scale_to: Math.max(2, mx(all.aspect_ratio)),
                    max: mx(all.aspect_ratio), n_over: 0, n_faces: all.aspect_ratio.length },
  };
  const cells = (b.facts && b.facts.cells) || 0;
  return {
    is_mesh: true, mesh_units: "mm", cell_count: cells, parts: [], up_axis: "+z",
    patches,
    quality: { cells, faces: all.non_ortho.length, engine_words: b.engine_words, units: "mm",
               max_non_ortho: Math.round(metrics.non_ortho.max * 10) / 10,
               max_skewness: Math.round(metrics.skewness.max * 1000) / 1000 },
    quality_fields: { basis: "owner_cell_max", metrics, patches: qp, hotspots: [] },
    regions: [{ name: "Wing", kind: "part", patches: ["Wing"] }, { name: "Flap", kind: "part", patches: ["Flap"] }],
  };
}

/** GET .../builds/{n}/quality[?metric=key] for a demo build, as render/quality_metrics answers it: every measure its
 *  surface payload carries a per-face array of (key, label, unit, better, limit, past, best, floor, range, ...), and
 *  with `metric` that measure's entry plus its per-face values. */
export function qualityOf(surf, b, metric = null) {
  const qf = (surf && surf.quality_fields) || {}, pats = qf.patches || {};
  const f32 = (s) => { const u = Uint8Array.from(atob(s), (c) => c.charCodeAt(0)); return new Float32Array(u.buffer); };
  const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
  const entryOf = (k, md) => {
    const rows = Object.entries(pats).filter(([, r]) => r && r[`${k}_b64`]);
    if (!rows.length) return null;
    let lo = Infinity, hi = -Infinity;
    for (const [, r] of rows) for (const v of f32(r[`${k}_b64`])) if (Number.isFinite(v) && Math.abs(v) < 1e29) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    const limit = num(md.limit), better = md.low === true ? "high" : limit != null ? "low" : null;
    const raw = String(md.label || k);
    return { key: k, label: raw.charAt(0).toUpperCase() + raw.slice(1), unit: String(md.unit || ""), better, limit,
             past: limit == null || !better ? null : better === "high" ? "below" : "above", best: num(md.best),
             floor: num(md.floor), boundary_limit: num(md.boundary_limit),
             range: Number.isFinite(lo) ? { min: lo, max: hi } : null, family: md.family || "shape", noun: qf.noun || "face",
             n_over: Number.isInteger(md.n_over) ? md.n_over : null, from: null, histogram: false,
             _rows: rows };
  };
  const all = Object.entries(qf.metrics || {}).map(([k, md]) => entryOf(k, md || {})).filter(Boolean);
  const bare = (e) => { const { _rows, ...rest } = e; return rest; };
  const out = { job_id: b.job_id, build: b.number, metrics: all.map(bare) };
  if (metric) {
    const e = all.find((x) => x.key === metric);
    if (!e) return null;
    out.field = { ...bare(e), patches: Object.fromEntries(e._rows.map(([n, r]) => [n, { [`${metric}_b64`]: r[`${metric}_b64`], count: r.count }])),
                  hotspots: (qf.hotspots || []).filter((h) => h && h.metric === metric), spread: null, counts: null };
  }
  return out;
}

/* ---------------------------------------------------------------- the fetch shim */

let _installed = null;
export const DEMO_REPLY = "This is a demo part: it is not connected to Opus, so nothing was sent or built.";

/** Answer the contract's paths for the demo part made from `seed` (default: the seed read from mock_data/). */
export function install({ seed = null, now = Date.now() } = {}) {
  if (_installed) return _installed;
  const useSeed = seed || globalThis.__WS_SEED__ || SEED;
  if (!useSeed) throw new Error("mock_workspace: no seed (await loadSeed() first)");
  const part = demoPart(useSeed, now);
  const real = globalThis.fetch.bind(globalThis);
  const json = (body, status = 200) => Promise.resolve(new Response(JSON.stringify(body),
    { status, headers: { "Content-Type": "application/json" } }));
  const sid = part.session;
  const byN = (n) => part.builds.find((b) => b.number === Number(n));
  const missing = () => json({ detail: "not in the demo" }, 404);
  const surfaces = new Map();
  const surfaceFor = (b, grid) => {
    // a test may put a payload of its own on a build (globalThis.__WS_SURFACE_FOR__ = {n: payload}), read at each request
    const own = globalThis.__WS_SURFACE_FOR__ && globalThis.__WS_SURFACE_FOR__[b.number];
    if (own) return own;
    const k = b.number + (grid ? "g" : "");
    if (!surfaces.has(k)) surfaces.set(k, surfaceOf(b, { grid }));
    return surfaces.get(k);
  };
  const history = { session_id: sid, job_id: "mockjob-14", geometry_filename: part.file, brief: null, choices: [],
    messages: [
      { role: "user", content: "External CFD at 40 m/s on the wing. y+ about 1, under 20 M cells." },
      { role: "assistant", content: "Built #1 at 6 mm base size. It passed at 1.4 M cells." },
      { role: "user", content: "find the best shape I can get under 20 M cells. Try growth 1.1-1.3 and base 2-8 mm." },
      // the contract's history additions (8.8) ride on Opus's last message, as the server will send them
      { role: "assistant", content: "The study is running: a map of 8, then more near the best. #14 is the best so far.",
        ...clone(useSeed.history_message) },
    ] };
  /* THE PROJECTS (GET /api/v1/projects, application/projects.py): the demo part is one project, its builds its runs;
     a test can add more rows as window.__WS_PROJECTS__ (read at each request). A rename is kept on the part. */
  const RUN_MARK = { passed: ["ok", "Ready"], notes: ["ok", "Ready"], concerns: ["ok", "Ready"],
                     not_reviewed: ["ok", "Ready"], not_delivered: ["bad", "Failed"],
                     building: ["live", "Running"], stopped: ["", "Cancelled"] };
  const runOf = (b) => {
    const [tone, words] = RUN_MARK[b.status] || ["", STATUS_WORDS[b.status] || b.status];
    return { id: b.job_id, status: b.status === "building" ? "running" : b.status === "not_delivered" ? "failed" : "succeeded",
             tone, status_words: words, verdict: STATUS_WORDS[b.status] || words, kind_words: "CFD external",
             created_at: b.started_at, ended_at: b.ended_at || null, build_number: b.number, is_rerun: false,
             build_name: b.study_id ? null : `Build ${pickerK(b.number)}` };
  };
  /* the server's build_name rule (persistence/repositories/project_repository._build_k): a single build's "Build k" */
  const pickerK = (n) => part.builds.filter((x) => !x.study_id && x.number <= n).length
    + new Set(part.builds.filter((x) => x.study_id && x.number < n).map((x) => x.study_id)).size;
  const titleOf = () => part.name || MOCK_TITLE(part.file);
  const projectOf = () => {
    const runs = part.builds.slice().sort((a, b) => b.number - a.number).map(runOf);
    return { id: sid, session_id: sid, title: titleOf(), name: part.name || null, file: part.file,
             created_at: runs.length ? runs[runs.length - 1].created_at : null,
             updated_at: runs.length ? runs[0].created_at : null, status: runs[0] ? runs[0].status : null,
             tone: runs[0] ? runs[0].tone : "", status_words: runs[0] ? runs[0].status_words : "No run yet",
             verdict: runs[0] ? runs[0].verdict : "No run yet", kind_words: "CFD external",
             latest_run_id: runs[0] ? runs[0].id : null, run_count: runs.length, runs };
  };
  const nameOf = () => ({ id: sid, session_id: sid, title: titleOf(), name: part.name || null, file: part.file });
  const routes = [
    // as the server cuts it: `limit` rows after the row `before` names, those a search `q` finds; a test's own answer
    // (globalThis.__WS_PROJECTS_ANSWER__(url, options, answer): a Response, a promise of one, or nothing) goes first
    [/^\/api\/v1\/projects$/, (m, u, o) => {
      const words = (u.searchParams.get("q") || "").toLowerCase().split(/\s+/).filter(Boolean);
      const all = [projectOf(), ...clone(globalThis.__WS_PROJECTS__ || [])].filter((p) => !words.length || (p
        && words.every((w) => [p.title, p.file, p.kind_words].filter(Boolean).join(" ").toLowerCase().includes(w))));
      const from = u.searchParams.get("before") ? all.findIndex((p) => p && p.id === u.searchParams.get("before")) + 1 : 0;
      const items = all.slice(from, from + (Number(u.searchParams.get("limit")) || all.length));
      const more = from + items.length < all.length;
      const answer = { items, more, next: more ? items[items.length - 1].id : null };
      const own = globalThis.__WS_PROJECTS_ANSWER__ && globalThis.__WS_PROJECTS_ANSWER__(u, o || {}, answer);
      return own || json(answer); }],
    [new RegExp(`^/api/v1/projects/${sid}$`), (m, u, o) => {
      if (o && String(o.method || "").toUpperCase() === "PATCH") {
        let body = {};
        try { body = JSON.parse(o.body || "{}"); } catch { body = {}; }
        part.name = String(body.name || "").replace(/\s+/g, " ").trim().slice(0, 120) || null;
        part.renames = (part.renames || []).concat([part.name]);
      }
      return json(nameOf()); }],
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)\/grid-surface$/, (m) => { const b = byN(m[1]); return b ? json(surfaceFor(b, true)) : missing(); }],
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)\/surface$/, (m) => { const b = byN(m[1]); return b ? json(surfaceFor(b, false)) : missing(); }],
    // the build's measures (render/quality_metrics): a test's own answers (globalThis.__WS_QUALITY_FOR__ = {n: {"": list,
    // key: field}}), else the demo surface's own
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)\/quality$/, (m, u) => {
      const b = byN(m[1]); if (!b) return missing();
      const k = u.searchParams.get("metric") || "", own = globalThis.__WS_QUALITY_FOR__ && globalThis.__WS_QUALITY_FOR__[b.number];
      if (own) return own[k] ? json(own[k]) : missing();
      const got = qualityOf(surfaceFor(b, false), b, k || null);
      return got ? json(got) : missing(); }],
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)\/outputs$/, (m) => { const b = byN(m[1]); return b ? json({ outputs: outputsOf(b, useSeed) }) : missing(); }],
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)\/histogram$/, (m, u) => {
      const b = byN(m[1]); return b ? json(histogramOf(b, u.searchParams.get("measure") || "scaled_jacobian")) : missing(); }],
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)\/details$/, (m, u) => {
      const b = byN(m[1]);
      const vs = String(u.searchParams.get("vs") || "").split(",").map(Number).filter((x) => Number.isInteger(x) && x > 0);
      return b ? json(detailsOf(part, b, vs, useSeed)) : missing(); }],
    // THE BUILD GRAPH (the pipeline canvas): the server's own graph of a realistic build (build_graph.json is
    // application/build_graph.graph_of over tests/unit/workspace/build_graph_records.py), told as this build's
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)\/graph$/, (m) => {
      // a test may tell one build as another graph of the seed's shape (a family's mesh still being made)
      const own = (globalThis.__WS_GRAPHS__ || {})[m[1]];
      if (own) return json({ ...clone(own), build: Number(m[1]) });
      const b = byN(m[1]);
      return b ? json({ ...clone(useSeed.build_graph), build: b.number }) : missing(); }],
    [/^\/api\/v1\/parts\/[^/]+\/studies\/([^/]+)\/graph$/, (m) => json({ ...clone(useSeed.study_graph), study: m[1] })],
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)\/spreads$/, (m) => { const b = byN(m[1]); return b ? json(spreadsOf(b)) : missing(); }],
    [/^\/api\/v1\/parts\/[^/]+\/builds\/(\d+)$/, (m) => { const b = byN(m[1]); return b ? json(clone(b)) : missing(); }],
    [/^\/api\/v1\/parts\/[^/]+\/builds$/, () => json({ builds: part.builds.map(summaryOf) })],
    [/^\/api\/v1\/parts\/[^/]+\/fields$/, () => json({ fields: clone(part.fields) })],
    [/^\/api\/v1\/parts\/[^/]+\/series$/, (m, u, o) => json(seriesOf(part, JSON.parse((o && o.body) || "{}")))],
    [/^\/api\/v1\/parts\/[^/]+\/studies\/([^/]+)\/stop$/, () => { part.study.status = "stopped"; return json({ ok: true }); }],
    [/^\/api\/v1\/parts\/[^/]+\/studies\/([^/]+)$/, () => json(clone(part.study))],
    [/^\/api\/v1\/parts\/[^/]+\/studies$/, () => json({ studies: [clone(part.study)] })],
    [/^\/api\/v1\/parts\/[^/]+\/versions$/, () => json({ versions: clone(part.versions) })],
    [/^\/api\/v1\/versions\/([^/]+)\/diff$/, (m, u) => {
      const v = part.versions.find((x) => x.id === decodeURIComponent(m[1]));
      const f = part.versions.find((x) => x.id === u.searchParams.get("from"));
      return v && f ? json(diffOf(part, v, f)) : missing(); }],
    [/^\/api\/v1\/versions\/([^/]+)\/bundle$/, (m) => {
      const v = part.versions.find((x) => x.id === decodeURIComponent(m[1]));
      return v ? json({ url: `#mock-bundle-${v.id}`, bytes: v.bundle.bytes }) : missing(); }],
    [/^\/api\/v1\/versions\/([^/]+)$/, (m, u, o) => {
      const i = part.versions.findIndex((x) => x.id === decodeURIComponent(m[1]));
      if (i < 0) return missing();
      if (o && String(o.method || "").toUpperCase() === "DELETE") { part.versions.splice(i, 1); return json({ ok: true }); }
      return json(clone(part.versions[i])); }],
    [/^\/api\/v1\/simulation\/mockjob-(\d+)\/surface$/, (m) => { const b = byN(m[1]); return b ? json(surfaceFor(b, false)) : missing(); }],
    [/^\/api\/v1\/simulation\/mockjob-(\d+)$/, (m) => { const b = byN(m[1]);
      return b ? json({ job_id: b.job_id, status: b.status === "building" ? "running" : "succeeded",
                        created_at: b.started_at, ended_at: b.ended_at }) : missing(); }],
    // a test may add messages after these (window.__WS_HISTORY_MORE__, read at each request: set it before the page
    // loads and they are the conversation a reload reads back)
    [new RegExp(`^/api/v1/chat/history/${sid}$`), () => json({ ...clone(history),
      messages: [...clone(history.messages), ...clone(globalThis.__WS_HISTORY_MORE__ || [])] })],
    [new RegExp(`^/api/v1/chat/engineer/${sid}/stop$`), () => json({ ok: true })],
    [/^\/api\/v1\/(ws\/ticket|chat\/ticket)/, () => json({ detail: "no stream in the demo" }, 404)],
    // a message to the demo part is kept (a test reads what it carried) and answered in one plain line
    [/^\/api\/v1\/chat\/message$/, (m, u, o) => {
      let body = {};
      try { body = JSON.parse((o && o.body) || "{}"); } catch { body = {}; }
      if (body.session_id !== sid) return null;
      part.sent.push(body);
      return json({ session_id: sid, reply: DEMO_REPLY, choices: [] }); }],
  ];
  /* THE PART AT EACH STAGE: the views the seed's build graphs name (their check's skin and findings, the repair's
     surfaces, the delivered mesh's surface and section), answered from mock_data/views/ (made by
     tests/ui/fixtures/stage_pictures.write_mock_views in the endpoints' own formats; url -> file in index.json). */
  const viewsAt = new URL("./mock_data/views/", import.meta.url);
  let viewIndex = null;
  const views = () => viewIndex || (viewIndex = real(new URL("index.json", viewsAt)).then((r) => (r.ok ? r.json() : {}))
    .catch(() => ({})));
  const VIEW_PATH = /^\/api\/v1\/(geometry|parts|simulation)\//;
  const serveView = (file) => real(new URL(file, viewsAt)).then((r) => (r.ok ? r.arrayBuffer() : null))
    .then((buf) => (buf ? new Response(buf, { status: 200, headers: { "Content-Type": file.endsWith(".bin")
      ? "application/octet-stream" : "application/json" } }) : missing()));
  globalThis.fetch = (u, o) => {
    let url;
    try { url = new URL(String(u && u.url ? u.url : u), globalThis.location.href); } catch { return real(u, o); }
    if (VIEW_PATH.test(url.pathname)) {
      return views().then((ix) => (ix[url.pathname] ? (part.calls.push(url.pathname), serveView(ix[url.pathname]))
        : route(url, u, o)));
    }
    return route(url, u, o);
  };
  const route = (url, u, o) => {
    for (const [re, fn] of routes) {
      const m = url.pathname.match(re);
      if (!m) continue;
      const r = fn(m, url, o || null);
      if (r) { part.calls.push(url.pathname); return r; }
    }
    return real(u, o);
  };
  part.calls = [];
  part.sent = [];
  _installed = part;
  globalThis.__wsMock = part;
  return part;
}

export function installed() { return _installed; }

/** Resolves once the demo part answers (?mock=1), or at once with null without it. Never rejects: a seed that cannot
 *  be read is said as a console warning and the page runs against the server. */
export const ready = mockOn()
  ? (async () => {
    SEED = globalThis.__WS_SEED__ || await loadSeed();
    return install({ seed: SEED });
  })().catch((e) => { console.warn("mock workspace", e); return null; })
  : Promise.resolve(null);
