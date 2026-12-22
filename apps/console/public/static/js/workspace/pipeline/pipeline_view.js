// Responsibility: The Pipeline view (v3, "the spine"): what the shown build really did, as one vertical spine of its
//                 stages read top to bottom from the server's build graph (application/build_graph.py) - each step with
//                 a small picture of the part at that stage, its name and time, its tool, its key number, and a thin bar
//                 of its real share of the build's time; a fix round is a dashed loop back up the spine. While the build
//                 runs: done steps tick with their numbers, the running step shows its real sub-steps against the one
//                 clock, no finish estimate, and only the CAD stages have pictures (no mesh until it is done). A family
//                 is one spine with "N of M" per step and a small picture per mesh. A click on a step slides the spine
//                 aside and brings the stage stack and the step's panel forward; Esc, a click outside or x slides back.
// Boundaries: read-only - it shows facts and has no inputs; a change is typed in the chat. Data only through the injected
//             api (buildGraph, studyGraph, listBuilds); pictures only through stage_pictures.js and the step's side
//             content only through step_panel.js (both owned by other slices, injectable for tests); the chip only
//             through setContext. A value the graph does not hold is left out, never guessed.
import * as stagePics from "./stage_pictures.js";
import { plain, stepPanel as defaultStepPanel } from "./step_panel.js";
import { WITH_MESH, statusRole, statusWord, stepTime } from "../frame/format.js";
import { buildName } from "../builds/picker.js";

export { stepTime };

const BEAT_MS = 1000;          // the clock's beat while a build runs
const LATE_MS = 600000;        // how long after a build's end its last pictures are still looked for (the job's own wait for them)
const SLIDE_MS = 300;          // the slide (css --wpl-t)
// the stages whose pictures are CAD, not mesh: the only ones drawn while a build runs (no mid-run mesh on screen)
/** the steps with a picture of the mesh, made as the step ends */
const PICTURED = new Set(["surface", "volume", "far_field", "layers", "quality", "fix"]);
const UNIT_WORDS = { 1: "mm", 10: "cm", 25.4: "in", 1000: "m", 304.8: "ft" };
const OP = { "<=": "\u2264", ">=": "\u2265", "<": "<", ">": ">", "==": "=" };

function h(tag, props, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false && c !== "") n.append(c);
  return n;
}
const SVG = "http://www.w3.org/2000/svg";
function sv(tag, attrs, parent) {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v));
  if (parent) parent.append(n);
  return n;
}
async function call(fn, ...a) {
  if (typeof fn !== "function") return null;
  try { return (await fn(...a)) ?? null; } catch { return null; }
}
const isNum = (v) => typeof v === "number" && isFinite(v);
const cap = (s) => String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1);

/* ------------------------------------------------------------------ the words, from the graph alone -------------- */
/** 51230 -> "51,230" */
export function count(v) { return isNum(v) ? Math.round(v).toLocaleString("en-US") : ""; }
/** 0.8 -> "0.8", 120 -> "120", 0.0412 -> "0.041" */
function dec(v) {
  if (!isNum(v)) return "";
  const a = Math.abs(v);
  return String(Number(v.toFixed(a >= 100 ? 0 : a >= 1 ? 1 : 3)));
}
function bytes(b) {
  if (!isNum(b) || b <= 0) return "";
  if (b >= 1e9) return `${(b / 1e9).toFixed(1)} GB`;
  if (b >= 1e6) return `${(b / 1e6).toFixed(1)} MB`;
  if (b >= 1e3) return `${Math.round(b / 1e3)} kB`;
  return `${b} B`;
}
const outOf = (node, key) => ((node.outputs || []).find((o) => o && o.key === key) || {}).value;
const plural = (n, one, many) => `${count(n)} ${n === 1 ? one : many}`;

/** "gmsh 4.15.2 · Frontal-Delaunay": the tool as the graph names it, with the algorithm this stage ran. */
export function toolWords(node) {
  const t = node && node.tool;
  if (!t || !t.name || node.kind === "check") return "";      // (the check is Hexera's own: its version is in Details)
  const parts = [`${t.name}${t.version ? ` ${t.version}` : ""}`];
  if (node.kind === "cad" && t.occ_version) parts.push(`OpenCASCADE ${t.occ_version}`);
  if (node.kind === "surface" && t.surface_algorithm) parts.push(t.surface_algorithm);
  if ((node.kind === "volume" || node.kind === "fix") && t.volume_algorithm) parts.push(t.volume_algorithm);
  return parts.join(" \u00b7 ");
}

function elementWords(node) {
  const n = outOf(node, "elements"), kinds = outOf(node, "kinds"), order = outOf(node, "order");
  const ks = kinds && typeof kinds === "object" ? Object.entries(kinds).filter(([, v]) => isNum(v) && v > 0) : [];
  let s = ks.length ? ks.map(([k, v]) => `${count(v)} ${k}`).join(", ") : isNum(n) ? plural(n, "element", "elements") : "";
  if (s && isNum(order) && order > 1) s += ` \u00b7 order ${order}`;
  return s;
}

/** The check's pass count over the checks that were judged: {passed, of} or null. */
function passCount(node) {
  const cs = (node.checks || []).filter((c) => c && isNum(c.passed));
  if (!cs.length) return null;
  return { passed: cs.reduce((a, c) => a + c.passed, 0), of: cs.reduce((a, c) => a + (isNum(c.of) ? c.of : 1), 0) };
}

/** The step's one key line: {text, role?}. Empty text when the graph has nothing to say. */
export function keyOf(node) {
  const k = node.kind;
  if (node.status === "skipped") {
    const n = (node.skipped || {}).check_errors;
    return { text: isNum(n) ? `${plural(n, "check problem", "check problems")} kept` : "" };
  }
  if (k === "cad") {
    const b = outOf(node, "bodies"), f = outOf(node, "faces");
    return { text: [isNum(b) ? plural(b, "body", "bodies") : "", isNum(f) ? plural(f, "face", "faces") : ""]
      .filter(Boolean).join(", ") };
  }
  if (k === "check") {
    const cs = (node.checks || []).filter((c) => c && c.name);
    if (cs.length) return { text: plain(cs.map((c) => c.name).join(", ")) };
    return { text: outOf(node, "clean") === true ? "clean" : "" };
  }
  if (k === "surface") {
    const t = outOf(node, "surface_triangles"), q = outOf(node, "surface_quads");
    return { text: [isNum(t) && t > 0 ? plural(t, "triangle", "triangles") : "", isNum(q) && q > 0 ? plural(q, "quad", "quads") : ""]
      .filter(Boolean).join(", ") };
  }
  if (k === "volume" || k === "fix" || k === "layers") return { text: elementWords(node) };
  if (k === "quality") {
    const pc = passCount(node);
    if (!pc) return { text: "" };
    return { text: `${pc.passed} of ${pc.of} pass`, role: pc.passed === pc.of ? "ok" : "warn" };
  }
  if (k === "review") return { text: (node.review || {}).summary || "" };
  if (k === "export") {
    const files = (node.outputs || []).filter((o) => o && o.label);
    return { text: files.map((o) => (/\((\.[a-z0-9]+)\)/i.exec(o.label) || [])[1] || (o.key === "report" ? "report" : o.label))
      .join(", ") };
  }
  return { text: "" };
}

function sizeWords(inputs) {
  return (inputs || []).filter((i) => i && i.key === "size" && i.value && isNum(i.value.size_mm)).map((i) => {
    const w = i.value.where, faces = w && Array.isArray(w.faces) ? w.faces.length : 0;
    return `${dec(i.value.size_mm)} mm${faces ? ` on ${plural(faces, "face", "faces")}` : ""}`;
  }).join(" \u00b7 ");
}

/** The step's lines beside it (besides its bar and its sub-steps): plain facts from the graph. */
export function linesOf(node) {
  const k = node.kind, d = node.detail || {}, out = [];
  if (k === "cad") {
    const file = ((node.inputs || []).find((i) => i.key === "file") || {}).value || d.file;
    const u = UNIT_WORDS[outOf(node, "unit_to_mm")];
    const unit = u ? `${u}${outOf(node, "unit_assumed") ? " (assumed)" : ""}` : "";
    if (file || unit) out.push([file, unit].filter(Boolean).join(" \u00b7 "));
    const b = outOf(node, "box_mm");
    if (Array.isArray(b) && b.length === 6 && b.every(isNum)) {
      out.push(`${dec(b[3] - b[0])} \u00d7 ${dec(b[4] - b[1])} \u00d7 ${dec(b[5] - b[2])} mm`);
    }
  } else if (k === "check") {
    for (const l of (node.log || []).slice(0, 2)) if (l && l.text) out.push(l.text);
  } else if (k === "repair" && node.status !== "skipped") {
    for (const l of (node.log || []).slice(0, 2)) if (l && l.text) out.push(l.text);
  } else if (k === "surface" || k === "fix") {
    const s = sizeWords(node.inputs);
    if (s) out.push(s);
  } else if (k === "quality") {
    const q = outOf(node, "quality"), under = outOf(node, "under_floor"), floor = outOf(node, "floor");
    const worst = q && isNum(q.min) ? `worst ${dec(q.min)}` : "";
    const below = isNum(under) && isNum(floor) ? `${count(under)} under ${dec(floor)}` : "";
    if (worst || below) out.push([worst, below].filter(Boolean).join(" \u00b7 "));
    const failed = [...new Set((node.checks || []).filter((x) => x && x.result === "failed" && x.name).map((x) => x.name))];
    for (const name of failed.slice(0, 2)) out.push(`! ${name}`);
  } else if (k === "review") {
    const dcs = node.decision;
    if (dcs && dcs.why) out.push(`${dcs.action === "rebuild" ? "\u21ba " : ""}${dcs.why}`);
  } else if (k === "export") {
    const s = (node.outputs || []).map((o) => bytes(o && o.bytes)).filter(Boolean);
    if (s.length) out.push(s.join(" \u00b7 "));
  }
  return out;
}

/** The name's time: "48 s", "skipped", or nothing. */
function timeOf(node) {
  if (node.status === "skipped") return "skipped";
  return isNum(node.seconds) ? stepTime(Math.max(1, node.seconds)) : "";
}

/* ------------------------------------------------------------------ the view ---------------------------------- */
export function createPipelineView(deps) {
  const { api = {}, setContext = () => {}, getContext = () => ({}), currentPart = () => ({}), run = null,
          picker = null, pictures = stagePics, stepPanel = defaultStepPanel, onPlace = null } = deps || {};
  const fn = { graph: api.buildGraph, study: api.studyGraph, builds: api.listBuilds };
  const S = { pics: new Map(), el: null, sid: null, n: null, graph: null, family: null, members: [], seq: 0, state: "idle",
              sel: null, stack: null, timer: 0, beat: 0, skew: 0, runSig: "", ro: null,
              closeTimer: 0 };
  let head, sub, status, clock, tree, treeBtn, body, work, pipe, list, lines, pop, popHead, stageBox, panelBox, hint, empty;
  let offPick = null;
  const folds = new Map();        // tree folder key -> opened or not, once the user has said

  /* ---------------------------------------------------------------- window hooks ------------------------------ */
  function mount(el, ctx) {
    S.el = el;
    el.classList.add("wpl");
    sub = h("span", { class: "wpl-sub" });
    if (offPick) offPick();
    offPick = picker ? picker.subscribe((what, n) => {
      if (what === "started" && S.el && Number.isInteger(n)) open(S.sid, n); else if (what === "builds") setTree();
    }) : null;
    status = h("span", { class: "wpl-status", hidden: true });
    clock = h("span", { class: "wpl-clock", hidden: true });
    treeBtn = h("button", { type: "button", class: "wpl-tree-btn", title: "Show or hide the builds", "aria-label": "Show or hide the builds" });
    treeBtn.append(sv("svg", { viewBox: "0 0 16 16" }));
    for (const d of ["M2.5 3.5h11v9h-11z", "M6.5 3.5v9"]) sv("path", { d }, treeBtn.firstChild);
    head = h("div", { class: "wpl-head" }, treeBtn, h("h2", { class: "wpl-title" }, "Pipeline"), sub, status, clock);
    tree = h("nav", { class: "wpl-tree", "aria-label": "The part's builds" });
    empty = h("div", { class: "wpl-empty", hidden: true });
    list = h("ol", { class: "wpl-steps", "aria-label": "Steps of the build" });
    lines = sv("svg", { class: "wpl-lines", "aria-hidden": "true" });
    pipe = h("div", { class: "wpl-pipe" }, lines, list);
    stageBox = h("div", { class: "wpl-stagebox" });
    panelBox = h("div", { class: "wpl-panel" });
    popHead = h("div", { class: "wpl-pop-hd" });
    hint = h("p", { class: "wpl-hint" }, "Click outside or press Esc to go back");
    pop = h("section", { class: "wpl-pop", id: "wpl-pop", "aria-hidden": "true", "aria-label": "The chosen step" },
      popHead, stageBox, panelBox, hint);
    work = h("div", { class: "wpl-work" }, pipe, pop);
    body = h("div", { class: "wpl-body" }, tree, h("div", { class: "wpl-main" }, empty, work));
    el.replaceChildren(head, body);
    showTree(treeKept());
    el.addEventListener("click", onClick);
    el.addEventListener("keydown", onKey);
    document.addEventListener("keydown", onDocKey);
    clearInterval(S.beat);
    S.beat = setInterval(beat, BEAT_MS);
    if (typeof ResizeObserver === "function") {
      S.ro = new ResizeObserver(() => drawLines());
      S.ro.observe(list);
    }
    const sid = (ctx && ctx.sid) || (currentPart() || {}).sid;
    const n = (getContext() || {}).build ?? (currentPart() || {}).build;
    open(sid, Number.isInteger(n) ? n : null);
  }

  function show(args = {}, ctx) {
    const a = args || {};
    const sid = a.sid || (ctx && ctx.sid) || (currentPart() || {}).sid;
    const n0 = Array.isArray(a.builds) && a.builds.length ? Number(a.builds[0]) : Number(a.build);
    const n = Number.isInteger(n0) ? n0 : null;
    if (a.study) { if (!S.family || S.family.study !== a.study || sid !== S.sid) open(sid, n, { study: a.study }); return; }
    if (sid !== S.sid || (n !== null && n !== S.n) ) open(sid, n);
  }

  function unmount() {
    if (offPick) offPick();
    offPick = null;
    clearTimeout(S.timer);
    clearTimeout(S.closeTimer);
    clearInterval(S.beat);
    disposeStack();
    document.removeEventListener("keydown", onDocKey);
    if (S.el) { S.el.removeEventListener("click", onClick); S.el.removeEventListener("keydown", onKey); }
    if (S.ro) S.ro.disconnect();
    S.ro = null;
    S.el = null;
    S.sel = null;
  }

  /** The chip changed: follow the build it names. */
  function onContext(ctx) {
    if (!S.el) return;
    const n = ctx && Number.isInteger(ctx.build) ? ctx.build : null;
    if (n !== null && n !== S.n && !(S.family && S.members.some((m) => m.number === n))) open(S.sid, n);
  }
  // the run box's existing pushes: a build or a family that is being made reads its graph again
  function onStudy(study) {
    if (S.family && study && study.id === S.family.study) refreshSoon();
  }
  function onWorker(msg) {
    const w = msg && msg.worker;
    if (!w) return;
    if (S.family ? (!msg.study_id || msg.study_id === S.family.study) : w.build === S.n) refreshSoon();
  }
  function refreshSoon(ms = 600) {
    clearTimeout(S.timer);
    S.timer = setTimeout(() => open(S.sid, S.n, { quiet: true }), ms);
  }

  /* ---------------------------------------------------------------- data ------------------------------------ */
  /** "Build 2 \u00b7 Fine": the build on screen, by the one name every window gives it. */
  const shownName = () => (picker && Number.isInteger(S.n) ? picker.rowLabel(picker.groups(), S.n) : "");

  /** Show build `n`, or with `study` the whole family or study it belongs to (one spine for all its meshes). A quiet
   *  re-read keeps what is shown. */
  async function open(sid, n, { quiet = false, study = null } = {}) {
    if (!S.el) return;
    const my = ++S.seq;
    if (sid !== S.sid) { S.graph = null; S.family = null; }
    if (quiet && S.family) study = S.family.study;
    S.sid = sid || null;
    if (!S.sid) { S.n = null; setEmpty("Open a part to see how its builds are made."); return; }
    if (n === null && !study) {
      const list0 = await call(fn.builds, S.sid);
      if (my !== S.seq || !S.el) return;
      const rows = list0 && Array.isArray(list0.builds) ? list0.builds : Array.isArray(list0) ? list0 : null;
      if (rows === null) { setEmpty("The builds of this part could not be read just now."); return; }
      const nums = rows.map((b) => b && b.number).filter(Number.isInteger);
      n = nums.length ? Math.max(...nums) : null;
      if (n === null) { S.n = null; setEmpty("No build yet. Its steps show here once Opus starts the first one."); return; }
    }
    const asked = study;
    if (!study && picker) {                       // one mesh of a family or study: opened with its others
      const g = picker.groups().find((x) => x.study && x.meshes.some((m) => m.n === n));
      if (g) study = g.study;
    }
    const moved = n !== S.n || (study || null) !== (S.family ? S.family.study : null);
    if (moved && !quiet) { closeStep({ instant: true }); }
    S.n = n;
    if (!quiet && (moved || !S.graph)) loading();
    let graph = null, members = [];
    if (study) {
      graph = await call(fn.study, S.sid, study);
      if (graph) {
        // each mesh's own graph: its pictures and its own key numbers (only the newest try of each slot is a run)
        members = await Promise.all((graph.runs || []).map(async (r) => ({ ...r, graph: await call(fn.graph, S.sid, r.number) })));
      }
      // one build asked for that is not among its study's meshes now (a replaced try): it is shown alone
      if (!asked && !members.some((m) => m.number === n)) { study = null; members = []; }
    }
    if (!study) graph = await call(fn.graph, S.sid, n);
    if (my !== S.seq || !S.el) return;
    if (!graph || !Array.isArray(graph.nodes)) {
      if (quiet && S.graph) return;           // a re-read that failed keeps what is on screen
      setEmpty(`${shownName() || (Number.isInteger(n) ? buildName(n) : "This family")} could not be read just now.`);
      return;
    }
    if (graph.now) {
      const t = Date.parse(graph.now);
      if (isFinite(t)) S.skew = t - Date.now();        // one clock: the server's
    }
    const of = study ? Math.max(graph.of || 0, members.length) : 0;
    S.members = members;
    S.family = study ? { study, of } : null;
    S.graph = graph;
    if (S.family) {
      // a family's or study's meshes: a tab for each, and the chosen one's own whole spine
      const m = members.find((x) => x.number === n && x.graph) || firstOf(members);
      if (!m) { setEmpty("None of these meshes has started yet."); return; }
      S.graph = m.graph;
      S.n = m.number;
    }
    render();
  }

  /** The mesh shown first: the newest finished one, else the one being made, else any that has a graph. */
  function firstOf(members) {
    const own = members.filter((m) => m.graph && Array.isArray(m.graph.nodes));
    const last = (f) => own.filter(f).sort((a, b) => b.number - a.number)[0];
    return last((m) => WITH_MESH.has(m.status)) || last((m) => m.status === "building") || own[0] || null;
  }
  function showMember(n) {
    const m = S.family && S.members.find((x) => x.number === n);
    if (!m || !m.graph || n === S.n) return;
    const was = S.sel;
    S.n = n;
    S.graph = m.graph;
    S.seq++;                              // a picture still coming for the mesh shown before is dropped
    closeStep({ instant: true });
    render();
    if (was && m.graph.nodes.some((x) => x.id === was)) openStep(was);
    if (familyLive()) refreshSoon();        // (a re-read under way was for the mesh before)
  }

  /* ---------------------------------------------------------------- the run on the page ---------------------- */
  const serverNow = () => Date.now() + S.skew;
  const isLive = () => !!S.graph && !!S.graph.live;
  const familyLive = () => !!S.family && S.members.some((m) => m.status === "building");

  /** The build ended within LATE_MS: its last pictures and Opus's view of them may still be on their way. */
  const justEnded = () => {
    const t = S.graph && !isLive() ? Date.parse(S.graph.ended_at || "") : NaN;
    return isFinite(t) && serverNow() - t < LATE_MS;
  };

  /** Every second while a build runs: the clocks move, and a change in the run box's own steps reads the graph again. */
  function beat() {
    if (!S.el || !S.graph) return;
    const going = isLive() || familyLive();
    if (!going && !justEnded()) return;
    if (going) tick();
    // a step that has ended and whose picture, or Opus's view of it, is still on its way: asked for again
    const waits = S.graph.nodes.some((n) => PICTURED.has(n.kind) && n.status === "done" && (!(n.views || []).length || !n.look));
    S.beats = (S.beats || 0) + 1;
    if (waits && S.beats % (going ? 5 : 10) === 0) refreshSoon(0);
    if (!going || !run) return;
    const r = run() || {};
    const steps = r.run ? [...(r.run.steps || []), ...(r.run.repair ? [r.run.repair] : [])] : [];
    const sig = JSON.stringify([r.job, steps.map((s) => [s.key, s.state, (s.steps || []).length]), !!(r.run && r.run.ended)]);
    if (sig !== S.runSig) {
      const first = !S.runSig;
      S.runSig = sig;
      if (!first) refreshSoon(300);
    }
  }
  function tick() {
    const now = serverNow();
    for (const t of S.el.querySelectorAll("[data-since]")) {
      const a = Date.parse(t.dataset.since);
      if (isFinite(a)) t.textContent = stepTime(Math.max(1, (now - a) / 1000));
    }
  }

  /* ---------------------------------------------------------------- drawing ---------------------------------- */
  function setEmpty(words) {
    S.state = "empty";
    S.graph = null;
    closeStep({ instant: true });
    empty.replaceChildren(h("p", {}, words));
    empty.hidden = false;
    work.hidden = true;
    status.hidden = true;
    clock.hidden = true;
    sub.textContent = shownName();
    setTree();
  }
  function loading() {
    S.state = "loading";
    empty.hidden = true;
    work.hidden = false;
    work.classList.add("is-loading");
  }

  function setHead() {
    const g = S.graph;
    sub.textContent = shownName();
    status.replaceChildren();
    clock.hidden = true;
    clock.removeAttribute("data-since");
    if (g.live) {
      const at = g.nodes.find((x) => x.status === "running");
      status.dataset.role = "busy";
      status.append(h("i", { class: "wpl-ring" }), at ? `Running \u00b7 ${at.label}` : "Running");
      status.hidden = false;
      if (g.started_at) {
        clock.dataset.since = g.started_at;
        clock.hidden = false;
      }
    } else {
      const word = statusWord(g.status);
      status.dataset.role = statusRole(g.status);
      status.append(h("i", { class: "wpl-dot" }), word);
      status.hidden = !word;
      if (isNum(g.seconds)) { clock.textContent = stepTime(g.seconds); clock.hidden = false; }
    }
  }

  /* THE TREE beside the pipeline (Areen, 21 Dec: a file explorer, not tabs): the part, its builds, and under a family or
     a study each of its meshes, with how each stands. A folder folds; a mesh or a single build is shown by its row. */
  const TREE_KEY = "hexera.pipeline.tree";
  function treeKept() { try { return localStorage.getItem(TREE_KEY) !== "off"; } catch { return true; } }
  function showTree(on) {
    body.classList.toggle("no-tree", !on);
    treeBtn.setAttribute("aria-pressed", on ? "true" : "false");
  }
  /** The builds as the picker groups them; the study on screen by its own members, who are read more often than the
   *  list, with a row for each mesh it plans and has not started. */
  function treeGroups() {
    const own = S.family ? S.members.map((m, i) => ({ n: m.number, name: memberName(m, i), status: m.status })) : [];
    while (S.family && own.length < S.family.of) own.push({ n: null, name: `Mesh ${own.length + 1}`, status: "" });
    const known = (picker ? picker.groups() : []).map((g) => ({
      key: g.key, name: `Build ${g.k}`, kind: g.kindWords, many: g.kind !== "single",
      meshes: S.family && g.study === S.family.study
        ? own.map((m) => ({ ...m, count: (g.meshes.find((x) => x.n === m.n) || {}).count || "" }))
        : g.meshes.map((m) => ({ n: m.n, name: m.name, status: m.row.status, count: m.count })),
    }));
    if (known.length || !S.family) return known;
    return [{ key: `s:${S.family.study}`, name: "Build", kind: "", many: true, meshes: own }];
  }
  /** How a build stands, as the pipeline's own hexagon: a tick, a cross, a mark to look at, a turning edge, or an empty
   *  dashed one not started. */
  const TREE_MARK = { ok: "M6.1 9.3 8.2 11.4 12 7.1", bad: "M6.8 6.8 11.2 11.2M11.2 6.8 6.8 11.2", warn: "M9 5.9V9.6M9 12V12.1" };
  const standing = (st) => (st === "building" ? { role: "busy", word: "running" }
    : st ? { role: statusRole(st), word: statusWord(st) } : { role: "wait", word: "not started" });
  function treeMark(role) {
    const g = sv("svg", { viewBox: "0 0 18 18" });
    sv("path", { class: "wpl-th", pathLength: 6, d: "M9 1.5 15.5 5.25V12.75L9 16.5 2.5 12.75V5.25Z" }, g);
    if (TREE_MARK[role]) sv("path", { class: "wpl-ti", d: TREE_MARK[role] }, g);
    return h("span", { class: "wpl-tm", "data-role": role, "aria-hidden": "true" }, g);
  }
  function leafRow(m, name) {
    const { role, word } = standing(m.status);
    return h("button", { type: "button", class: "wpl-row wpl-mesh", role: "treeitem", tabindex: -1, "data-mesh": m.n, "data-role": role,
                         "aria-current": m.n !== null && m.n === S.n ? "true" : null, disabled: m.n === null,
                         title: cap(word), "aria-label": `${name}, ${word}` },
      treeMark(role), h("span", { class: "wpl-tn" }, name), m.count ? h("span", { class: "wpl-tc" }, m.count) : null);
  }
  function setTree() {
    if (!tree) return;
    const had = tree.contains(document.activeElement) ? document.activeElement : null;
    const back = had && (had.dataset.mesh ? `[data-mesh="${had.dataset.mesh}"]` : had.dataset.fold ? `[data-fold="${CSS.escape(had.dataset.fold)}"]` : null);
    const groups = treeGroups();
    const cadNode = S.graph && S.graph.nodes.find((x) => x.kind === "cad");
    const file = cadNode && ((((cadNode.inputs || []).find((x) => x.key === "file") || {}).value) || (cadNode.detail || {}).file);
    // (is-in: the way from the part to the mesh on screen, drawn brighter)
    const branch = (inside, on) => h("li", { role: "none", class: on ? "is-in" : null }, inside);
    const items = groups.map((g) => {
      if (!g.many) return branch(leafRow(g.meshes[0], g.name), g.meshes[0].n === S.n);
      const holds = g.meshes.some((m) => m.n === S.n);
      const on = folds.has(g.key) ? folds.get(g.key) : holds;
      const done = g.meshes.filter((m) => WITH_MESH.has(m.status)).length;
      return branch([
        h("button", { type: "button", class: "wpl-row wpl-folder", role: "treeitem", tabindex: -1, "data-fold": g.key,
                      "aria-expanded": on ? "true" : "false" },
          h("i", { class: "wpl-chev", "aria-hidden": "true" }), h("span", { class: "wpl-tn" }, g.name),
          g.kind ? h("span", { class: "wpl-tk" }, g.kind) : null, h("span", { class: "wpl-tc" }, `${done}/${g.meshes.length}`),
          // one segment a mesh: how the whole study stands, read without opening it
          h("span", { class: "wpl-tb", "aria-hidden": "true" }, g.meshes.map((m) => h("i", { "data-role": standing(m.status).role })))),
        on ? h("ul", { role: "group" }, g.meshes.map((m) => branch(leafRow(m, m.name), m.n !== null && m.n === S.n))) : null], holds);
    });
    tree.replaceChildren(...(items.length ? [h("div", { class: "wpl-tree-part", title: file || null }, file || "Part"),
      h("ul", { class: "wpl-tree-list", role: "tree", "aria-label": "Builds" }, items)] : []));
    const stop = (back && tree.querySelector(back)) || tree.querySelector('[aria-current="true"]') || tree.querySelector(".wpl-row:not(:disabled)");
    if (stop) { stop.tabIndex = 0; if (back) stop.focus({ preventScroll: true }); }
  }
  function onTreeKey(e) {
    const at = e.target.closest(".wpl-row");
    if (!at) return;
    const all = [...tree.querySelectorAll(".wpl-row:not(:disabled)")], i = all.indexOf(at);
    let to = null;
    if (e.key === "ArrowDown") to = all[i + 1];
    else if (e.key === "ArrowUp") to = all[i - 1];
    else if (e.key === "Home") to = all[0];
    else if (e.key === "End") to = all[all.length - 1];
    else if (at.dataset.fold && ((e.key === "ArrowRight" && at.getAttribute("aria-expanded") === "false")
      || (e.key === "ArrowLeft" && at.getAttribute("aria-expanded") === "true"))) { e.preventDefault(); fold(at); return; }
    else if (e.key === "ArrowRight") to = at.dataset.fold ? all[i + 1] : null;
    else if (e.key === "ArrowLeft") { const f = at.closest("ul[role=group]"); to = f && f.parentElement.querySelector(".wpl-folder"); }
    else return;
    e.preventDefault();
    if (to) { at.tabIndex = -1; to.tabIndex = 0; to.focus(); }
  }
  function fold(row) { folds.set(row.dataset.fold, row.getAttribute("aria-expanded") !== "true"); setTree(); }

  function subRows(node, live) {
    const steps = (node.steps || []).filter((s) => s && (s.label || s.key));
    if (!steps.length) return null;
    return h("ul", { class: "wpl-sss" }, steps.map((s) => {
      const running = s.status === "running";
      const t = running ? h("span", { class: "wpl-ss-t", "data-since": s.started_at || null })
        : h("span", { class: "wpl-ss-t" }, isNum(s.seconds) ? stepTime(Math.max(1, s.seconds)) : "", live ? " \u2713" : "");
      return h("li", { class: `wpl-ss${running ? " is-now" : " is-done"}`, "data-key": s.key },
        h("span", { class: "wpl-ss-n" }, s.label || cap(s.key)), t);
    }));
  }

  /** A step's marker: a hexagon with a core. The core says done, the ring alone waiting or skipped. */
  function markOf(node, live) {
    const st = node.status;
    const how = st === "running" ? "is-run" : st === "waiting" ? "is-todo" : st === "skipped" ? "is-skip"
      : st === "failed" ? "is-bad" : live && st === "done" ? "is-tick" : st === "done" ? "is-done" : "";
    const g = sv("svg", { viewBox: "0 0 18 18" });
    sv("path", { class: "wpl-hex", pathLength: 6, d: "M9 1.5 15.5 5.25V12.75L9 16.5 2.5 12.75V5.25Z" }, g);
    if (how === "is-tick") sv("path", { class: "wpl-hex-tick", d: "M6 9.2 8.2 11.4 12.2 6.9" }, g);
    else if (["is-done", "is-run", "is-bad"].includes(how)) sv("path", { class: "wpl-hex-core", d: "M9 5.4 12.1 7.2V10.8L9 12.6 5.9 10.8V7.2Z" }, g);
    return h("span", { class: `wpl-mk ${how}`.trim(), "aria-hidden": "true" }, g);
  }

  function stepEl(node, i) {
    const g = S.graph, live = !!g.live;
    const st = node.status || "";
    const todo = st === "waiting";
    const time = timeOf(node);
    const key = keyOf(node);
    const tool = st === "skipped" ? ((node.skipped || {}).why || "") : toolWords(node);
    const tx = h("div", { class: "wpl-tx" },
      h("div", { class: "wpl-n" }, h("b", { class: "wpl-name" }, node.label || cap(node.kind)),
        time ? h("span", { class: "wpl-time" }, time)
          : st === "running" && node.started_at ? h("span", { class: "wpl-time", "data-since": node.started_at }) : null),
      !todo && tool ? h("div", { class: "wpl-tool" }, tool) : null,
      !todo && key.text ? h("div", { class: "wpl-key", "data-role": key.role || null }, key.text) : null,
      st === "running" ? h("div", { class: "wpl-key wpl-nomesh" }, "running") : null);
    const mid = h("div", { class: "wpl-mid" });
    if (!todo) {
      // the bar: this step's real share of the build's time (a finished single build only: nothing is estimated)
      if (!live && isNum(node.seconds) && isNum(g.seconds) && g.seconds > 0 && st !== "skipped") {
        const share = Math.min(1, node.seconds / g.seconds);
        mid.append(h("div", { class: "wpl-bar", "data-share": share.toFixed(4), title: `${Math.round(share * 100)} % of the build's time` },
          h("i", { style: `width:${Math.max(share * 100, 0.6).toFixed(2)}%` })));
      }
      for (const l of linesOf(node)) mid.append(h("div", { class: "wpl-line" }, l));
      // the mesher's own sub-steps: rows against the clock on the step at work, one quiet line on a finished one
      if (st === "running") {
        const rows = subRows(node, live);
        if (rows) mid.append(rows);
      } else {
        const said = (node.steps || []).filter((x) => x && (x.label || x.key))
          .map((x) => `${x.label || cap(x.key)}${isNum(x.seconds) ? ` ${stepTime(Math.max(1, x.seconds))}` : ""}`);
        if (said.length) mid.append(h("div", { class: "wpl-said", title: said.join("\n") }, said.join(" \u00b7 ")));
      }
    }
    const pic = h("div", { class: `wpl-pic ${slotClass(st, isLive())}`, "data-node": node.id });
    const words = [node.label, time, tool, key.text].filter(Boolean).join(", ");
    return h("li", { class: `wpl-step is-${st || "none"}`, "data-node": node.id, "data-i": i, tabindex: 0, role: "button",
                     "aria-label": words, "aria-expanded": "false", "aria-controls": "wpl-pop" },
      pic, markOf({ ...node, status: st }, live), tx, mid);
  }

  /** A mesh's name: its slot's ("Coarse"), else as the one build picker names it ("Mesh 10"), else by its place. */
  function memberName(m, i) {
    if (m.slot_name) return cap(m.slot_name);
    const said = picker && picker.rowLabel ? String(picker.rowLabel(picker.groups(), m.number) || "") : "";
    return said.includes(" \u00b7 ") ? said.split(" \u00b7 ").pop() : `Mesh ${i + 1}`;
  }
  /** a picture slot with no picture: while the build is at work every step waits in a dashed slot, done or not (a mesh
   *  is shown only once the build is done; the CAD stages' pictures replace theirs); on a finished or failed build it
   *  is an empty box of the same size (the spine stays aligned), never a frame */
  function slotClass(st, running) {
    if (st === "skipped") return "is-none";
    return running ? "is-empty" : "is-blank";
  }

  function render() {
    S.state = "ready";
    empty.hidden = true;
    work.hidden = false;
    work.classList.remove("is-loading");
    const g = S.graph;
    work.classList.toggle("is-live", isLive());
    setHead();
    setTree();
    list.replaceChildren(...g.nodes.map((node, i) => stepEl(node, i)));
    tick();
    if (S.sel) {
      const node = g.nodes.find((x) => x.id === S.sel);
      if (node) markOn(S.sel); else closeStep({ instant: true });
      if (node) fillPanel(node);
    }
    requestAnimationFrame(drawLines);
    fillPictures();
  }

  /** The small pictures (stage_pictures.js): each from the side Opus chose for its step. A step's picture comes as
   *  the step ends, and stays on screen while the graph is read again (only a new or changed one is drawn). */
  async function fillPictures() {
    const g = S.graph, my = S.seq;
    const allowed = (graph, node) => node && node.status !== "skipped" && node.status !== "waiting"
      && node.status !== "running";
    const place = (slot, pic) => {
      if (!slot || !pic || !pic.el) return;
      slot.replaceChildren(pic.el);
      slot.classList.remove("is-empty", "is-blank");
    };
    // each picture is drawn at its slot's own size (every slot is the same box, with a picture or without)
    const sizeOf = (sel) => {
      const slot = list.querySelector(sel);
      if (!slot) return null;
      const r = slot.getBoundingClientRect();
      return r.width > 0 && r.height > 0 ? { width: Math.round(r.width), height: Math.round(r.height) } : null;
    };
    const sz = sizeOf(".wpl-pic:not(.is-none)");
    const slotOf = (node) => list.querySelector(`.wpl-pic[data-node="${CSS.escape(node.id)}"]`);
    const keyOf = (node) => JSON.stringify([S.sid, S.n, node.id, (node.views || []).map((v) => v.url.replace(/[?&](X-|sig|Expires).*$/i, "")), node.look, sz]);
    const due = [];
    for (const node of g.nodes) {
      if (!allowed(g, node) || !((node.views || []).length || node.kind === "export")) continue;
      const kept = S.pics.get(node.id);
      if (kept && kept.key === keyOf(node)) place(slotOf(node), kept.pic); else due.push(node);
    }
    if (!due.length) return;
    const map = await call(pictures.stagePictures, g, { sid: S.sid, build: S.n, only: due.map((n) => n.id), ...(sz || {}) });
    if (my !== S.seq || !(map instanceof Map)) return;
    for (const node of due) if (map.get(node.id)) S.pics.set(node.id, { key: keyOf(node), pic: map.get(node.id) });
    for (const node of g.nodes) {
      if (!allowed(g, node)) continue;
      if (map.has(node.id)) place(slotOf(node), map.get(node.id));
    }
  }

  /** The spine, one straight line from step to step (dashed after the running one), and the return track: every fix
   *  round leaves the spine to the left and joins ONE line back up to the mesh it remade. */
  function drawLines() {
    if (!S.el || !S.graph || !list.isConnected) return;
    const base = pipe.getBoundingClientRect(), top = base.top - pipe.scrollTop;
    const marks = [...list.querySelectorAll(".wpl-step")].map((li) => {
      const r = li.querySelector(".wpl-mk").getBoundingClientRect();
      return { id: li.dataset.node, x: r.left - base.left + r.width / 2, y: r.top - top + r.height / 2,
               todo: li.classList.contains("is-waiting"), run: li.classList.contains("is-running") };
    });
    lines.replaceChildren();
    lines.setAttribute("width", String(Math.ceil(base.width)));
    lines.setAttribute("height", String(Math.ceil(pipe.scrollHeight)));
    if (marks.length < 2) return;
    const X = Math.round(marks[0].x) + 0.5, GAP = 13;
    const firstTodo = marks.findIndex((m, i) => i > 0 && (m.todo || marks[i - 1].run));
    for (let i = 1; i < marks.length; i++) {
      sv("line", { x1: X, y1: marks[i - 1].y + GAP, x2: X, y2: marks[i].y - GAP,
                   class: `wpl-spine${firstTodo > 0 && i >= firstTodo ? " is-todo" : ""}` }, lines);
    }
    const at = (id) => marks.find((m) => m.id === id);
    const to = at("volume") || at("surface");
    const loops = (S.graph.edges || []).filter((e) => e.kind === "loop").map((e) => at(e.to)).filter((m) => m && to && m.y > to.y);
    if (!loops.length) return;
    const lane = X - 24, near = X - 13, R = 8;
    for (const m of loops) {
      sv("path", { class: "wpl-loop", "data-from": m.id, "data-to": to.id,
                   d: `M${near} ${m.y}H${lane + R}Q${lane} ${m.y} ${lane} ${m.y - R}V${to.y + R}Q${lane} ${to.y} ${lane + R} ${to.y}H${near}` }, lines);
    }
    sv("path", { class: "wpl-ah", d: `M${near - 4} ${to.y - 3.5}L${near} ${to.y}L${near - 4} ${to.y + 3.5}` }, lines);
  }

  /* ---------------------------------------------------------------- the slide -------------------------------- */
  function markOn(id) {
    for (const li of list.querySelectorAll(".wpl-step")) {
      const on = li.dataset.node === id;
      li.classList.toggle("is-on", on);
      li.setAttribute("aria-expanded", on ? "true" : "false");
    }
  }
  function disposeStack() {
    if (S.stack && typeof S.stack.dispose === "function") { try { S.stack.dispose(); } catch { /* its own */ } }
    S.stack = null;
  }
  function fillPanel(node) {
    const meta = [node.status === "skipped" ? "skipped" : timeOf(node), toolWords(node)]
      .filter(Boolean).join(" \u00b7 ");
    popHead.replaceChildren(h("b", { class: "wpl-pop-name" }, node.label || cap(node.kind)),
      meta ? h("span", { class: "wpl-pop-meta" }, meta) : null,
      h("button", { type: "button", class: "wpl-x", "aria-label": "Close", title: "Close (Esc)" }, "\u00d7"));
    let panel = null;
    const opts = {
      sid: S.sid, build: S.n,
      // the export's signed links expire: the panel asks for the node again, read fresh from the server, at a click
      freshFiles: async (nd) => {
        const g = await call(fn.graph, S.sid, S.n);
        return (g && Array.isArray(g.nodes) && g.nodes.find((x) => x.id === (nd || node).id)) || null;
      },
      // a check finding's place was clicked: whoever shows places on the part hears it (deps.onPlace, and an event)
      onPlace: (info) => {
        if (typeof onPlace === "function") { try { onPlace(info); } catch { /* its own */ } }
        if (S.el) S.el.dispatchEvent(new CustomEvent("wpl-place", { detail: info, bubbles: true }));
      },
    };
    try { panel = stepPanel(node, S.graph, opts); } catch { panel = null; }
    panelBox.replaceChildren(...(panel instanceof Node ? [panel] : []));
  }
  function openStep(id) {
    const node = S.graph && S.graph.nodes.find((x) => x.id === id);
    if (!node) return;
    clearTimeout(S.closeTimer);
    const switched = S.sel !== id;
    S.sel = id;
    markOn(id);
    fillPanel(node);
    if (switched || !S.stack) {
      disposeStack();
      stageBox.replaceChildren();
      try {
        S.stack = pictures.stageStack(S.graph, id, stageBox, { sid: S.sid, build: S.n });
      } catch { S.stack = null; }
    }
    work.classList.add("is-sel");
    pop.setAttribute("aria-hidden", "false");
    setContext({ build: S.n, step: node.label });
  }
  function closeStep({ instant = false } = {}) {
    if (!work) return;
    const was = S.sel;
    S.sel = null;
    work.classList.remove("is-sel");
    pop.setAttribute("aria-hidden", "true");
    if (list) markOn(null);
    clearTimeout(S.closeTimer);
    const clear = () => { disposeStack(); stageBox.replaceChildren(); panelBox.replaceChildren(); popHead.replaceChildren(); };
    if (instant) clear(); else S.closeTimer = setTimeout(clear, SLIDE_MS);
    if (was && !instant) {
      const li = list.querySelector(`.wpl-step[data-node="${CSS.escape(was)}"]`);
      if (li && S.el.contains(document.activeElement)) li.focus({ preventScroll: true });
      if (Number.isInteger(S.n)) setContext({ build: S.n });
    }
  }

  function onClick(e) {
    if (e.target.closest(".wpl-tree-btn")) {
      const on = body.classList.contains("no-tree");
      try { localStorage.setItem(TREE_KEY, on ? "on" : "off"); } catch { /* not kept */ }
      showTree(on);
      return;
    }
    const row = e.target.closest(".wpl-row");
    if (row && tree.contains(row)) {
      const n = Number(row.dataset.mesh);
      if (row.dataset.fold) fold(row);
      else if (S.family && S.members.some((m) => m.number === n)) showMember(n);
      else if (n !== S.n) open(S.sid, n);
      return;
    }
    const li = e.target.closest(".wpl-step");
    if (li && list.contains(li)) { openStep(li.dataset.node); return; }
    if (!S.sel) return;
    if (e.target.closest(".wpl-x")) { closeStep(); return; }
    // a click outside the chosen stage (and not on the header's picker) slides back
    if (!pop.contains(e.target) && !e.target.closest(".wpl-head, .wpl-tree")) closeStep();
  }
  function onKey(e) {
    if (tree.contains(e.target)) { onTreeKey(e); return; }
    const li = e.target.closest && e.target.closest(".wpl-step");
    if (!li) return;
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openStep(li.dataset.node); return; }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next = e.key === "ArrowDown" ? li.nextElementSibling : li.previousElementSibling;
      if (next) { next.focus(); if (S.sel) openStep(next.dataset.node); }
    }
  }
  function onDocKey(e) {
    if (e.key !== "Escape" || !S.sel || !S.el || e.defaultPrevented || S.el.closest("[hidden]")) return;
    closeStep();
  }

  return {
    mount, show, unmount, onContext, onStudy, onWorker, refreshSoon, openStep, closeStep,
    get state() { return { sid: S.sid, build: S.n, status: S.state, selected: S.sel, family: S.family && S.family.study }; },
  };
}
