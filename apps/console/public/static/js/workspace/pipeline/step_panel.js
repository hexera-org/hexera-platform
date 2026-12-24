// Responsibility: THE STEP PANEL of the v3 Pipeline (p3_step_selected): what goes under the chosen stage's render -
//                 why this tool, the sub-steps from the mesher's own log as bars on one clock, what went in and what
//                 came out, the log - and each kind's own content (v2 panel_*): the file read (CAD in), each finding
//                 with where it is (Check), what the repair changed or why it was skipped (Repair), the sizes asked with
//                 Opus's note and the sizes measured (Surface mesh), the box (Far field), the mesher Opus chose and why
//                 (Volume mesh), the layers asked and built (Layers), the worst values, limits and worst spots
//                 (Quality), each round Opus judged with before -> after (Opus review, Fix), the files (Export).
// Owns: stepPanel(node, graph, opts) -> HTMLElement, and its look (css/ws_step_panel.css, loaded here).
// Boundaries: reads only the node and its graph as the server sends them (application/build_graph.py and
//             build_graph_detail.py). A value the data does not hold is not drawn: no placeholder, no guess, no
//             default. It keeps nothing: an export link is re-read through opts.freshFiles at the click (signed urls
//             expire), never cached. Clicking a finding's place goes out through opts.onPlace; nothing else is sent.
// Collaborates with: the spine helper that draws the stage stack and calls this; registry.css for the stylesheet.
import { css } from "../registry.js";

css("/static/css/ws_step_panel.css");

// ------------------------------------------------------------------------------------------------------- the words
const isNum = (v) => typeof v === "number" && isFinite(v);
const has = (v) => v !== undefined && v !== null && v !== "" && !(Array.isArray(v) && !v.length)
  && !(typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length);
const obj = (v) => (v && typeof v === "object" && !Array.isArray(v) ? v : {});
const list = (v) => (Array.isArray(v) ? v : []);

/** 398,112 / 2.7 / 0.129 / 203: whole numbers grouped, others to three significant figures. */
export function num(v) {
  if (!isNum(v)) return has(v) ? String(v) : "";
  if (Number.isInteger(v) || Math.abs(v) >= 1000) return Math.round(v).toLocaleString("en-US");
  if (Math.abs(v) >= 100) return String(Math.round(v));
  return String(Number(v.toPrecision(3)));
}
const mm = (v) => (isNum(v) ? `${num(v)} mm` : "");
const pct = (v) => (isNum(v) ? `${num(v)} %` : "");
/** "48 s", "2 min 10 s", "1 h 4 min" (the spine's own form) */
export function stepTime(seconds) {
  const t = Math.round(Number(seconds) || 0);
  if (!(t > 0)) return "";
  if (t < 60) return `${t} s`;
  const hh = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  if (hh) return `${hh} h${m ? ` ${m} min` : ""}`;
  return `${m} min${s ? ` ${String(s).padStart(2, "0")} s` : ""}`;
}
function bytes(b) {
  if (!isNum(b)) return "";
  if (b >= 1e9) return `${num(b / 1e9)} GB`;
  if (b >= 1e6) return `${num(b / 1e6)} MB`;
  if (b >= 1e3) return `${Math.round(b / 1e3)} kB`;
  return `${b} B`;
}
function clock(iso) {
  const d = iso ? new Date(iso) : null;
  return d && !isNaN(d) ? d.toLocaleTimeString("en-GB", { hour12: false }) : "";
}
const epoch = (iso) => { const t = iso ? Date.parse(iso) : NaN; return isNaN(t) ? null : t / 1000; };
/** "first_mm" -> "First", "volume_mesher" -> "Volume mesher" */
function words(key) {
  const t = String(key || "").replace(/_(mm|m|s|pct|deg|mm2)$/, "").replace(/_/g, " ").trim();
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : "";
}
const yes = (v) => (v === true ? "yes" : v === false ? "no" : "");
const plural = (n, one, many) => `${num(n)} ${n === 1 ? one : many || `${one}s`}`;
function boxSize(box) {
  const b = list(box);
  if (b.length !== 6 || !b.every(isNum)) return "";
  return `${[0, 1, 2].map((i) => num(Math.abs(b[i + 3] - b[i]))).join(" \u00d7 ")} mm`;
}
/** A check's own sentence as a person writes it: "4 pair(s) of faces cross" -> "4 pairs of faces cross". */
export function plain(text) {
  let t = String(text || "").trim(), n = null;
  t = t.replace(/(\d[\d,]*)|\b(\w+)\((s|es)\)/g, (all, d, w, end) => {
    if (d) { n = Number(d.replace(/,/g, "")); return all; }
    if (n === 1) return w;
    return w === "vertex" ? "vertices" : w + end;
  });
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : "";
}
function where(w) {
  if (typeof w === "string") return w;
  const o = obj(w);
  for (const k of ["faces", "parts", "bodies", "edges"]) if (list(o[k]).length) {
    const n = o[k].length;
    return `on ${plural(n, k.slice(0, -1).replace("bodie", "body"), k)}`;
  }
  return "";
}
/** a command's bookkeeping, not its value (application/build_graph._CONTROL_META, and where it applies) */
const META = new Set(["id", "op", "key", "where", "note", "sources", "warnings", "done", "did"]);
/** A mesher command's value in a few words: "0.8 mm on 2 faces", "tetrahedra, order 2", "5 · first 0.05 mm". */
function commandValue(v) {
  const parts = [];
  for (const [k, x] of Object.entries(obj(v))) {
    if (META.has(k) || !has(x)) continue;
    if (isNum(x)) {
      if (/_mm$/.test(k)) parts.push(k === "size_mm" ? mm(x) : `${words(k).toLowerCase()} ${mm(x)}`);
      else if (k === "count") parts.push(num(x));
      else parts.push(`${words(k).toLowerCase()} ${num(x)}`);
    } else if (k === "unit" && typeof x === "string") parts.push(`in ${x}`);
    else if (typeof x === "string") parts.push(k === "kind" || k === "algorithm" || k === "method" || k === "engine"
      || k === "direction" ? x : `${words(k).toLowerCase()} ${x}`);
    else if (Array.isArray(x) && x.every((y) => typeof y === "string" || isNum(y))) parts.push(x.join(", "));
    else if (typeof x === "boolean") parts.push(`${words(k).toLowerCase()} ${yes(x)}`);
  }
  const w = where(obj(v).where);
  return [parts.join(", "), w].filter(Boolean).join(" ");
}
const FROM = { user: "You said", measured: "Measured", derived: "Worked out", plan: "From the plan", card: "From the card" };

// --------------------------------------------------------------------------------------------------------- the DOM
function h(tag, cls, ...kids) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  for (const k of kids.flat(Infinity)) if (k !== null && k !== undefined && k !== false && k !== "") n.append(k);
  return n;
}
/** A section: its small heading (with what sits on its right), then its body; nothing when the body is empty. */
function sec(title, aside, ...body) {
  const kids = body.flat(Infinity).filter((k) => k instanceof Node);
  if (!kids.length) return null;
  const s = h("section", "sp-sec", h("h4", "sp-h", h("span", "", title), aside ? h("span", "sp-aside", aside) : null),
    ...kids);
  s.dataset.sec = title;
  return s;
}
/** A row: its words on the left, its value on the right (and a quiet note after the value) - under the words when both
 *  do not fit on one line (css .sp-row, whatever the value is). A note of several words has the line under them, in every
 *  row alike, so the values of a list stay one under the other. Nothing with no value. */
function row(label, value, note, mark) {
  if (!has(value) && value !== 0) return null;
  const r = h("div", `sp-row${note && note.length > 22 ? " is-noted" : ""}`, h("span", "sp-k", label),
    h("span", "sp-v", h("span", "", mark ? dot(mark) : null, String(value)), note ? h("span", "sp-note", ` ${note}`) : null));
  r.dataset.k = label;
  return r;
}
/** A value that changed, "0.8 mm \u2192 0.6 mm": each of the two whole, the new one on its own line when both do not fit. */
function changedValue(was, now) {
  return h("span", "sp-v sp-ch", h("span", "sp-was", was), " ",
    now === null ? null : h("span", "sp-to", h("span", "sp-arrow", "\u2192"), " ", h("span", "sp-now", now)));
}
/** A KEY NUMBER of the step: the row at the panel's top, the value large over its few words. */
function fact(label, value, note, mark) {
  const r = row(label, value, note, mark);
  if (r) r.classList.add("sp-fact");
  return r;
}
function sub(text) { return has(text) ? h("div", "sp-sub", String(text)) : null; }
function dot(mark) {
  const d = h("i", `sp-dot is-${mark}`);
  d.setAttribute("aria-hidden", "true");
  return d;
}
const markOf = (result) => (result === "passed" || result === true ? "ok"
  : result === "failed" || result === false ? "bad" : null);
function quote(note, sources) {
  const kids = [];
  if (has(note)) kids.push(h("p", "sp-why", String(note)));
  for (const s of list(sources)) {
    if (!has(s.quote)) continue;
    kids.push(h("div", "sp-src", `${FROM[s.from] || words(s.from) || "From"}: \u201c${s.quote}\u201d`));
  }
  return kids;
}

// ------------------------------------------------------------------------------------------------ shared sections
/** The sub-steps from the log as bars on the step's own clock: each bar starts where the step started and is as long
 *  as it took (a running step: up to now). Without times on the clock the bars follow one another by their seconds. */
function stepsSection(steps, graph) {
  const now = epoch(graph && graph.now);
  const rows = list(steps).map((s) => {
    const a = epoch(s.started_at), b = epoch(s.ended_at);
    let secs = isNum(s.seconds) ? s.seconds : a !== null && b !== null ? b - a : null;
    const running = s.status === "running";
    if (running && secs === null && a !== null && now !== null && now >= a) secs = now - a;
    return { s, a, secs, running };
  }).filter((r) => r.s && (r.s.label || r.s.key) && !(r.secs === 0 && !r.running));
  if (!rows.length) return null;
  const timed = rows.every((r) => r.a !== null && r.secs !== null);
  let t0 = 0, total = 0;
  if (timed) {
    t0 = Math.min(...rows.map((r) => r.a));
    total = Math.max(...rows.map((r) => r.a + r.secs)) - t0;
  } else total = rows.reduce((n, r) => n + (r.secs || 0), 0);
  let at = 0;
  const lines = rows.map((r) => {
    const left = total > 0 ? (timed ? (r.a - t0) / total : at / total) : 0;
    const width = total > 0 && r.secs !== null ? r.secs / total : 0;
    at += r.secs || 0;
    const fill = h("i", `sp-fill${r.running ? " is-running" : ""}`);
    fill.style.left = `${(left * 100).toFixed(3)}%`;
    fill.style.width = `${(width * 100).toFixed(3)}%`;
    const time = r.running ? [h("span", "sp-live", "running"), r.secs !== null ? ` ${stepTime(r.secs)}` : ""]
      : stepTime(r.secs);
    const el = h("div", "sp-step", h("div", "sp-row", h("span", "sp-k", r.s.label || words(r.s.key)),
      h("span", "sp-v", time)), h("div", "sp-track", fill));
    el.dataset.key = r.s.key || "";
    if (r.secs !== null) el.dataset.seconds = String(r.secs);
    if (r.running) el.dataset.running = "";
    return el;
  });
  return sec("Steps, from the log", stepTime(total), lines);
}
function logSection(log) {
  const lines = list(log).filter((l) => l && has(l.text)).map((l) =>
    h("div", "sp-line", l.at ? h("span", "sp-at", clock(l.at)) : null, h("span", "sp-txt", String(l.text))));
  return lines.length ? sec("Log", "", h("div", "sp-log", lines)) : null;
}
/** One key number per node, said as the next step takes it in ("51,230 triangles"). */
function summary(n) {
  if (!n) return "";
  const d = obj(n.detail), out = Object.fromEntries(list(n.outputs).map((o) => [o.key, o.value]));
  switch (n.kind) {
    case "cad": {
      const c = obj(d.counts);
      return [isNum(c.bodies) ? plural(c.bodies, "body", "bodies") : "", isNum(c.faces) ? plural(c.faces, "face") : ""]
        .filter(Boolean).join(" \u00b7 ");
    }
    case "check": {
      const f = list(d.findings);
      const k = f.reduce((s, x) => s + (isNum(x.count) ? x.count : 1), 0);
      return f.length ? `${num(k)} found` : d.clean === true ? "clean" : "";
    }
    case "repair":
      if (n.skipped) return "the part as read";
      return isNum(obj(d.counts).fixed) && isNum(obj(d.counts).found)
        ? `${num(d.counts.fixed)} of ${num(d.counts.found)} fixed` : "";
    case "surface": {
      const t = isNum(d.triangles) ? d.triangles : out.surface_triangles;
      const q = isNum(d.quads) ? d.quads : out.surface_quads;
      return [isNum(t) && t ? plural(t, "triangle") : "", isNum(q) && q ? plural(q, "quad") : ""]
        .filter(Boolean).join(" \u00b7 ");
    }
    case "far_field": return boxSize(d.box_mm) ? `${boxSize(d.box_mm)} box` : "";
    case "layers": return layerWords(d);
    case "volume": case "fix": {
      const e = isNum(d.elements) ? d.elements : out.elements;
      return isNum(e) ? plural(e, "element") : "";
    }
    case "quality": {
      const c = list(d.checks || n.checks).filter((x) => isNum(x.passed) && isNum(x.of));
      return c.length ? `${c.reduce((s, x) => s + x.passed, 0)} of ${c.reduce((s, x) => s + x.of, 0)} checks pass` : "";
    }
    default: return "";        // (Opus's review hands on a decision, said in the round itself, not a number)
  }
}
/** What came in: each wire into this step, said as the step before it hands it over. */
function inRows(node, graph) {
  const nodes = list(graph && graph.nodes);
  return list(graph && graph.edges).filter((e) => e.to === node.id).map((e) => {
    const from = nodes.find((n) => n.id === e.from);
    const s = summary(from);
    return s ? row("In", s, `from ${from.label || words(from.kind)}`) : null;
  });
}
function checksSection(checks, title = "Checks") {
  const c = list(checks).filter((x) => x && x.name);
  if (!c.length) return null;
  const judged = c.filter((x) => isNum(x.passed) && isNum(x.of));
  const aside = judged.length ? `${judged.reduce((s, x) => s + x.passed, 0)} of ${judged.reduce((s, x) => s + x.of, 0)} pass` : "";
  const BY = { opus: "Opus", product: "product check", limits: "your limit" };
  return sec(title, aside, c.map((x) => {
    const lim = has(x.op) && has(x.limit) ? `${{ ">=": "\u2265", "<=": "\u2264" }[x.op] || x.op} ${num(x.limit)}` : "";
    const val = has(x.value) ? num(x.value) : x.result === "not_judged" ? "not judged"
      : x.of > 1 ? `${num(x.passed)} of ${num(x.of)}` : "";
    const r = row(plain(x.name), val || (x.result === "passed" ? "passed" : x.result === "failed" ? "failed" : ""),
      [lim, BY[x.by] && !String(x.name).toLowerCase().includes(BY[x.by]) ? BY[x.by] : ""].filter(Boolean).join(" \u00b7 "), markOf(x.of > 1 ? (x.passed === x.of) : x.result));
    return r;
  }));
}
function picturesSection(pictures) {
  const p = list(pictures).filter((x) => x && x.url);
  if (!p.length) return null;
  return sec("Pictures", "", p.map((x) => {
    const img = h("img", "sp-pic");
    img.src = x.url; img.alt = x.caption || ""; img.loading = "lazy";
    return h("figure", "sp-fig", img, has(x.caption) ? h("figcaption", "sp-sub", x.caption) : null);
  }));
}
function stats(label, m, unit = "") {
  const o = obj(m);
  const u = (v) => (isNum(v) ? `${num(v)}${unit}` : "");
  if (isNum(o.min) && isNum(o.max)) return row(label, `${num(o.min)} \u2013 ${u(o.max)}`, isNum(o.median) ? `median ${u(o.median)}` : "");
  const bits = Object.entries(o).filter(([, v]) => isNum(v)).map(([k, v]) => `${k} ${u(v)}`);
  return bits.length ? row(label, bits.join(" \u00b7 ")) : null;
}

// --------------------------------------------------------------------------------------------------------- per kind
function cad(n) {
  const d = obj(n.detail), u = obj(d.units), r = obj(d.reader), c = obj(d.counts), s = obj(d.shape);
  const ap = /10303\s+(\d+)/.exec(String(d.schema || ""));
  const fmt = [d.format ? String(d.format).toUpperCase() : "", ap ? `AP${ap[1]}` : ""].filter(Boolean).join(" ");
  const UNIT = { 1: "mm", 10: "cm", 1000: "m", 25.4: "inch", 304.8: "foot" };
  const unit = isNum(u.unit_to_mm) ? UNIT[u.unit_to_mm] || `\u00d7 ${num(u.unit_to_mm)} to mm` : "";
  const reader = [r.name ? `${r.name}${r.version ? ` ${r.version}` : ""}` : "",
                  r.occ_version ? `OpenCASCADE ${r.occ_version}` : ""].filter(Boolean).join(" \u00b7 ");
  return {
    facts: [fact("Bounding box", boxSize(d.box_mm)), fact("Bodies", num(c.bodies)), fact("Faces", num(c.faces)),
            fact("Edges", num(c.edges))],
    a: [sec("File", "", row("Name", d.file), row("Format", fmt), row("Size", bytes(d.bytes)),
            row("Units", unit, u.assumed === true ? "assumed" : u.assumed === false ? "from the file" : ""))],
    more: [sec("Part", "", row("Diagonal", mm(d.diag_mm)), row("Closed", yes(s.closed)), row("Bonded", yes(s.bonded)),
               row("Surfaces only", yes(s.surface)), row("Triangles", num(s.triangles)), row("Faces from", s.faces_from),
               row("Solid made from faces", yes(s.solid_from_faces)), row("Read by", reader))],
  };
}

/** what the check measured, in words, with the unit it is in ("" none, "u" the part's own, "u3" its cube) */
const MEASURED = { solids: ["Solids", ""], shells: ["Shells", ""], bodies: ["Bodies", ""], faces: ["Faces", ""],
                   edges: ["Edges", ""], diag: ["Diagonal", "u"], max_tolerance: ["Largest tolerance", "u"],
                   faces_outside_shells: ["Loose faces", ""], volume_mm3: ["Volume", "mm\u00b3"],
                   check_triangles: ["Triangles tested", ""], crossing_pairs_tested: ["Face pairs tested", ""] };
function check(n, graph, opts) {
  const d = obj(n.detail), f = list(d.findings), m = obj(d.measured);
  const unit = d.units || "";
  const findings = f.map((x, i) => {
    const places = list(x.places).slice(0, 3).map((p, j) => {
      const at = list(p.at).filter(isNum);
      const bits = [at.length === 3 ? `at ${at.map(num).join(", ")}${unit ? ` ${unit}` : ""}` : "",
                    isNum(p.size) ? `${num(p.size)}${unit ? ` ${unit}` : ""} across` : "",
                    isNum(p.length) ? `${num(p.length)}${unit ? ` ${unit}` : ""} long` : "",
                    isNum(p.count) && p.count > 1 ? plural(p.count, "spot") : ""].filter(Boolean).join(" \u00b7 ");
      if (!bits) return null;
      const el = h(opts.onPlace ? "button" : "div", "sp-place", bits);
      if (opts.onPlace) {
        el.type = "button";
        el.addEventListener("click", (e) => { e.stopPropagation(); opts.onPlace({ node: n, finding: x, place: p }); });
      }
      el.dataset.place = `${i}:${j}`;
      return el;
    });
    const more = list(x.places).length - places.length;
    const says = plain(x.message) || words(x.code);
    // the count is said once: beside the words only when they do not hold it
    const count = isNum(x.count) && !new RegExp(`(^|\\D)${num(x.count)}(\\D|$)`).test(says) ? num(x.count) : "";
    const r = h("div", "sp-find", h("div", "sp-find-w", dot(x.severity === "error" ? "warn" : "quiet"),
      h("span", "sp-txt", says), count ? h("span", "sp-note", count) : null),
      places, more > 0 ? h("div", "sp-place", `and ${more} more places`) : null);
    r.dataset.code = x.code || "";
    return r;
  });
  const total = f.reduce((t, x) => t + (isNum(x.count) ? x.count : 1), 0);
  const size = (v, u) => (u === "u" ? unit : u);
  const measured = Object.entries(m).filter(([, v]) => isNum(v));
  const top = isNum(m.bodies) ? ["bodies", "faces", "edges"] : ["solids", "faces", "edges"];
  return {
    facts: [f.length ? fact("Problems found", num(total), "", "warn") : fact("Clean", yes(d.clean), "", markOf(d.clean)),
            top.map((k) => fact(MEASURED[k][0], num(m[k]))),
            d.complete === false ? fact("Check", "not finished", "", "warn") : null,
            fact("Time", stepTime(d.seconds) || (isNum(d.seconds) ? "under 1 s" : ""))],
    a: [sec("Found", "", h("div", "sp-finds", findings))],
    wide: true,
    more: [sec("Measured", "", measured.filter(([k]) => !top.includes(k)).map(([k, v]) => {
      const [label, u] = MEASURED[k] || [words(k), /_mm$/.test(k) ? "mm" : ""];
      return row(label, [num(v), size(v, u)].filter(Boolean).join(" "));
    }), row("Check version", d.version))],
  };
}

const OUTCOME = { repaired: "Repaired", partly_repaired: "Partly repaired", unchanged: "Unchanged",
                  unrepairable: "Could not be repaired" };
function repair(n, graph) {
  if (n.skipped) {
    const s = obj(n.skipped);
    const chk = list(graph && graph.nodes).find((x) => x.kind === "check");
    const kept = list(obj(chk && chk.detail).findings).filter((x) => x.severity === "error");
    const cadNode = list(graph && graph.nodes).find((x) => x.kind === "cad");
    return {
      facts: [fact(s.check_errors === 1 ? "Problem kept" : "Problems kept", isNum(s.check_errors) ? num(s.check_errors) : "")],
      top: [has(s.why) ? h("p", "sp-lead", String(s.why)) : null],
      a: [sec("Kept as found", "", h("div", "sp-finds", kept.map((x) => h("div", "sp-find", h("div", "sp-find-w", dot("warn"),
        h("span", "sp-txt", plain(x.message) || words(x.code)))))))],
      wide: true,
      more: [sec("Set by", "", row("Repair", s.by === "request" ? "off, at your request" : s.by ? `off, by ${s.by}` : "")),
          sec("In and out", "", row("Out", summary(cadNode), "as read, unchanged"))],
    };
  }
  const d = obj(n.detail), c = obj(d.counts);
  const changes = list(d.changes).filter(has).map((t) => h("div", "sp-item", h("div", "sp-txt", String(t))));
  const problems = list(d.problems).map((p) => {
    const loc = obj(p.location);
    const placeWords = [list(loc.faces).length ? plural(loc.faces.length, "face") : "",
                        list(loc.bodies).length ? plural(loc.bodies.length, "body", "bodies") : ""].filter(Boolean);
    return h("div", "sp-item", row(p.says || words(p.type), mm(p.change_mm) || (p.status ? words(p.status) : ""), "",
      p.status && p.status !== "fixed" ? "warn" : null),
      sub([p.why, ...placeWords, p.over_allowed ? "over the allowed change" : ""].filter(Boolean).join(" \u00b7 ")));
  });
  const ratio = (r) => (r === 1 ? "no change" : isNum(r) ? `${(r - 1) * 100 >= 0 ? "+" : "\u2212"}${num(Math.abs((r - 1) * 100))} %` : "");
  const log = list(n.log).filter((l) => !(l && !l.at && l.text === d.summary));
  return {
    log,
    facts: [fact("Problems fixed", isNum(c.found) && isNum(c.fixed) ? `${num(c.fixed)} of ${num(c.found)}` : ""),
            fact("Largest change", mm(d.max_change_mm), isNum(d.allowed_change_mm) ? `allowed ${mm(d.allowed_change_mm)}` : ""),
            fact("Meshes with Hexera", yes(d.meshes_with_hexera), "", markOf(d.meshes_with_hexera)),
            fact("Time", stepTime(d.seconds))],
    a: [sec("Changed", "", changes)],
    b: [sec("Problems", "", problems)],
    more: [sec("Same part?", "", row("Volume", ratio(d.volume_ratio)), row("Size", ratio(d.size_ratio)),
               has(d.check) ? sub(d.check) : null),
           sec("Summary", "", has(d.summary) ? h("p", "sp-why", String(d.summary)) : null),
           sec("In and out", "", row("Out", OUTCOME[d.outcome] || words(d.outcome)),
               row("Engine", { crs: "CAD repair", v5: "CAD repair v5", v3: "CAD repair v3" }[d.engine] || d.engine))],
  };
}

function asked(cmds) {
  return list(cmds).map((c) => h("div", "sp-item", row(words(c.op), commandValue(c)), quote(c.note, c.sources),
    sub(c.did)));
}
function surface(n, graph) {
  const d = obj(n.detail);
  const parts = Object.entries(obj(d.measured_by_part));
  return {
    facts: [fact("Triangles", num(d.triangles)), isNum(d.quads) && d.quads > 0 ? fact("Quads", num(d.quads)) : null,
            asFact(stats("Edge lengths", d.measured, " mm"))],
    a: [sec("Sizes asked", "", asked(d.asked))],
    more: [sec("In and out", "", inRows(n, graph)),
           parts.length > 1 ? sec("Edge lengths by part", "", parts.map(([k, v]) => stats(k, v, " mm"))) : null],
  };
}
const asFact = (r) => { if (r) r.classList.add("sp-fact"); return r; };
function farField(n, graph) {
  const d = obj(n.detail), b = list(d.box_mm);
  const corner = (i) => b.slice(i, i + 3).map(num).join(", ");
  return {
    a: [sec("Asked", "", asked(d.asked))],
    facts: [fact("Size", boxSize(d.box_mm)), fact("Flow", d.flow)],
    more: [sec("Domain box", "",
            b.length === 6 && b.every(isNum) ? sub(`from ${corner(0)} to ${corner(3)} mm`) : null,
            row("Patches", list(d.patches).join(", ")),
            row("Openings", list(d.openings).map((o) => (typeof o === "string" ? o : o.name || o.id)).filter(Boolean)
              .join(", ")),
            typeof d.fluid === "string" ? row("Fluid", d.fluid)
              : Object.entries(obj(d.fluid)).filter(([, v]) => isNum(v) || typeof v === "string")
                .map(([k, v]) => row(`Fluid ${words(k).toLowerCase()}`, num(v)))),
        sec("In and out", "", inRows(n, graph))],
  };
}
function volume(n, graph) {
  const d = obj(n.detail), ch = obj(d.chosen), m = obj(d.mesher);
  const why = [];
  for (const c of list(ch.commands)) why.push(...quote(c.note, c.sources));
  for (const a of list(ch.applied)) why.push(h("p", "sp-why", String(a)));
  const elemCmd = list(ch.commands).find((c) => c.op === "elements");
  const mesher = [m.name ? `${m.name}${m.version ? ` ${m.version}` : ""}` : "", m.volume_algorithm].filter(Boolean)
    .join(" \u00b7 ");
  const kinds = Object.entries(obj(d.kinds)).filter(([, v]) => isNum(v));
  const ORDER = { 1: "linear", 2: "quadratic" };
  return {
    facts: [kinds.length === 1
      ? fact(`${ORDER[d.order] ? `${words(ORDER[d.order])} ` : ""}${kinds.length && ORDER[d.order] ? kinds[0][0] : words(kinds[0][0])}`, num(kinds[0][1]))
      : fact(`${ORDER[d.order] ? `${words(ORDER[d.order])} elements` : "Elements"}`, num(d.elements)),
            fact("Nodes", num(d.nodes)), fact("Mesher", mesher), fact("Mesher's own time", stepTime(d.mesh_seconds))],
    a: [sec("Why this tool", why.length ? "Opus" : "", why)],
    b: [kinds.length > 1 ? sec("Elements", "", kinds.map(([k, v]) => row(words(k), num(v)))) : null],
    more: [sec("In and out", "", inRows(n, graph), elemCmd ? row("Elements asked", commandValue(elemCmd)) : null,
               row("Threads", num(d.threads)))],
  };
}
/** The wall by its layers, as the run box says it: every layer, fewer and none add up to the wall. */
function layerWords(d) {
  const s = obj(d.shares);
  if (!isNum(s.every_pct)) return isNum(d.cover_pct) ? `${pct(d.cover_pct)} of the layers asked` : "";
  return [`all ${s.asked > 1 ? `${num(s.asked)} ` : ""}layers on ${pct(s.every_pct)} of the wall`,
          s.fewer_pct ? `fewer on ${pct(s.fewer_pct)}` : "", s.none_pct ? `none on ${pct(s.none_pct)}` : ""].filter(Boolean).join(", ");
}
function layers(n, graph) {
  const d = obj(n.detail), j = obj(d.top_jump), s = obj(d.shares);
  return {
    facts: [...(isNum(s.every_pct) ? [fact("Wall with every layer", pct(s.every_pct)), fact("With fewer", s.fewer_pct ? pct(s.fewer_pct) : ""),
                                      fact("With none", s.none_pct ? pct(s.none_pct) : "")]
      : [fact("Layers built, of those asked", isNum(d.cover_pct) ? pct(d.cover_pct) : "")]), fact("Layers, on average", num(d.built)),
            fact("Top layer jump", isNum(j.median) ? `${num(j.median)}` : "", isNum(j.warn_above)
              ? `median \u00b7 warns above ${num(j.warn_above)}` : "median",
              isNum(j.median) && isNum(j.warn_above) && j.median > j.warn_above ? "warn" : null)],
    a: [sec("Asked", "", asked(d.asked))],
    b: [sec("Built", "",
            list(d.found).map((g, i) => row(g.id ? words(g.id) : `Group ${i + 1}`,
              isNum(g.any_pct) ? pct(g.any_pct) : isNum(g.cover) && g.cover <= 1 ? pct(g.cover * 100) : "",
              [list(g.faces).length ? plural(g.faces.length, "face") : "", isNum(g.asked) ? `${g.asked} asked` : "",
               isNum(g.median) ? `median ${num(g.median)}` : ""].filter(Boolean).join(" \u00b7 "))))],
    more: [sec("In and out", "", inRows(n, graph))],
  };
}
function spotWords(w) {
  const what = list(w.touches_what).map((t) => (typeof t === "string" ? t : t && (t.says || t.what || t.kind)))
    .filter(Boolean);
  const at = list(w.at_mm).filter(isNum);
  return [w.part, what[0], !w.part && !what.length && at.length === 3 ? `at ${at.map(num).join(", ")} mm` : ""]
    .filter(Boolean).join(" \u00b7 ");
}
function quality(n) {
  const d = obj(n.detail), q = obj(d.quality);
  const others = Object.entries(q).filter(([k, v]) => !["min", "p1", "median", "max"].includes(k)
    && (isNum(v) || typeof v === "string" || typeof v === "boolean"));
  return {
    facts: [fact("Worst", num(q.min), isNum(d.floor) ? `limit ${num(d.floor)}` : ""),
            fact("Under the limit", isNum(d.under_floor) ? (d.under_floor ? plural(d.under_floor, "element") : "none") : "",
              "", isNum(d.under_floor) && d.under_floor > 0 ? "bad" : null),
            fact("Worst 1 %", num(q.p1)), fact("Median", num(q.median))],
    a: [checksSection(d.checks || n.checks, "Each limit")],
    b: [sec("Worst spots", list(d.worst_elements).length ? plural(list(d.worst_elements).length, "spot") : "",
            list(d.worst_elements).map((w, i) => row(spotWords(w) || `Spot ${i + 1}`, num(w.shape ?? w.value)))),
        picturesSection(n.pictures)],
    more: [sec("Shape", "", others.map(([k, v]) => row(words(k), typeof v === "boolean" ? yes(v) : num(v))),
               stats("Growth", d.growth), stats("Gap to CAD", d.gap_to_cad, " mm"))],
  };
}

/** The numbers a round compares, each as [its words, how to say it]: before -> after. */
const ROUND_ROWS = [
  ["Worst shape", (x) => num(obj(x.quality).min)],
  ["Under the limit", (x) => num(x.under_floor)],
  ["Elements", (x) => num(x.elements)],
  ["Nodes", (x) => num(x.nodes)],
  ["Sizes", (x) => (isNum(obj(x.size_mm).min) && isNum(obj(x.size_mm).max)
    ? `${num(x.size_mm.min)}\u2013${num(x.size_mm.max)} mm` : "")],
  ["Growth", (x) => num(obj(x.growth).max)],
  ["Gap to CAD", (x) => mm(obj(x.gap_to_cad).max)],
];
function beforeAfter(r) {
  const b = obj(r.before), a = r.after ? obj(r.after) : null;
  const rows = ROUND_ROWS.map(([label, say]) => {
    const x = say(b), y = a ? say(a) : "";
    if (!x && !y) return null;
    const el = h("div", "sp-row sp-ba", h("span", "sp-k", label), changedValue(x, a ? y : null));
    el.dataset.k = label;
    return el;
  });
  return sec(a ? "Before \u2192 after" : "Measured", "", rows);
}
function changedRows(changed) {
  return list(changed).map((c) => {
    const now = commandValue({ ...obj(c.value), where: undefined });
    const was = c.was ? commandValue(c.was) : "";
    const w = where(obj(c.value).where) || (isNum(c.faces) ? `on ${plural(c.faces, "face")}` : "");
    const el = h("div", "sp-item", h("div", "sp-row", h("span", "sp-k", [words(c.key), w].filter(Boolean).join(" ")),
      was ? changedValue(was, now) : h("span", "sp-v", now)),
      quote(c.note, c.sources));
    el.dataset.change = c.key || "";
    return el;
  });
}
function roundBlock(r, i) {
  const saw = obj(r.saw), dec = obj(r.decided);
  const a = [
    sec("Saw", "", has(saw.summary) ? h("p", "sp-why", String(saw.summary)) : null,
        list(saw.lines).map((l) => row(l.says || l.id, has(l.measured) ? num(l.measured) : l.passed === true
          ? "passed" : l.passed === false ? "failed" : "", "", markOf(l.passed))),
        list(saw.product_check).map((p) => row(p.what, has(p.measured) ? num(p.measured) : "",
          p.not_judged ? "product check \u00b7 not judged" : "product check", p.not_judged ? null : "bad"))),
    sec("Decided", has(dec.action) ? words(dec.action) : "", has(dec.why) ? h("p", "sp-why", String(dec.why)) : null),
    sec("Changed", "", changedRows(r.changed)),
  ];
  const b = [beforeAfter(r)];
  const body = h("div", "sp-cols", h("div", "sp-col", a), h("div", "sp-col", b));
  const el = h("div", "sp-round", h("div", "sp-round-h", h("span", "", `Round ${i + 1}`),
    has(dec.action) ? h("span", "sp-aside", words(dec.action)) : null), body);
  el.dataset.round = String(i + 1);
  return el;
}
function review(n) {
  const rounds = list(obj(n.detail).rounds);
  return { top: [h("div", "sp-rounds", rounds.map(roundBlock))] };
}
function fix(n, graph) {
  const d = obj(n.detail), r = obj(d.round), m = obj(d.mesher);
  const mesher = [m.name ? `${m.name}${m.version ? ` ${m.version}` : ""}` : "", m.volume_algorithm].filter(Boolean)
    .join(" \u00b7 ");
  const out = Object.fromEntries(list(n.outputs).map((o) => [o.key, o.value]));
  return {
    facts: [fact("Elements", num(out.elements)), fact("Nodes", num(out.nodes)), fact("Mesher", mesher)],
    a: [sec("Why this round", "Opus", has(obj(r.decided).why) ? h("p", "sp-why", String(r.decided.why)) : null),
        sec("Changed", "", changedRows(r.changed))],
    b: [r.before ? beforeAfter(r) : null,
        checksSection(n.checks)],
    more: [sec("In and out", "", inRows(n, graph))],
  };
}
function exportKind(n, graph, opts) {
  const d = obj(n.detail), files = list(d.files);
  const total = files.reduce((s, f) => s + (isNum(f.bytes) ? f.bytes : 0), 0);
  const rows = files.map((f) => {
    const name = has(f.label) ? f.label : f.name;
    const label = h("span", "sp-k", h("span", "", name), has(f.name) && f.name !== name ? h("span", "sp-sub", f.name) : null);
    const size = h("span", "sp-v", bytes(f.bytes));
    if (!f.url) return h("div", "sp-row sp-file", label, size);
    const a = h("a", "sp-row sp-file", label, size, h("span", "sp-dl", "Download"));
    a.href = f.url;
    a.setAttribute("download", f.name || "");
    a.rel = "noopener";
    if (typeof opts.freshFiles === "function") {
      // a signed link expires: the click asks for the file's link again and follows that one, never the drawn one
      a.addEventListener("click", async (e) => {
        e.preventDefault();
        e.stopPropagation();
        let fresh = null;
        try { fresh = await opts.freshFiles(n); } catch { fresh = null; }
        const same = list(fresh).find((x) => x && x.url && (x.name || x.label) === (f.name || f.label)
          && (x.kind || "") === (f.kind || ""));
        if (!same) return;
        const go = document.createElement("a");
        go.href = same.url;
        go.setAttribute("download", same.name || "");
        go.rel = "noopener";
        go.style.display = "none";
        document.body.append(go);
        go.click();
        go.remove();
      });
    }
    return a;
  });
  return {
    top: [sec("Files", files.length ? `${plural(files.length, "file")}${total ? ` \u00b7 ${bytes(total)}` : ""}` : "", rows),
        ],
    more: [sec("Asked for", "", row("Formats", list(d.formats).map((x) => `.${x}`).join(", "))),
           sec("In and out", "", inRows(n, graph))],
  };
}
const KINDS = { cad, check, repair, surface, far_field: farField, volume, layers, quality, review, fix,
                export: exportKind };
/** Which steps' own times go in the bars: the node's (the volume's steps live on the node and its detail alike). */
const stepsOf = (n) => list(n.steps).length ? n.steps : list(obj(n.detail).steps);

/** THE PANEL for one step of the graph: an element to put under the stage stack. `opts`: onPlace({node, finding,
 *  place}) when a finding's place is clicked; freshFiles(node) -> files with fresh links, read at each download. */
export function stepPanel(node, graph, opts = {}) {
  const n = obj(node);
  const root = h("div", "sp");
  root.dataset.kind = n.kind || "";
  if (n.id) root.dataset.node = n.id;
  let parts = {};
  try {
    const fn = KINDS[n.kind];
    parts = fn ? fn(n, graph || {}, opts || {}) : {};
  } catch (e) {
    try { console.warn("step panel:", e); } catch { /* no console */ }
  }
  const nodes = (v) => list(v).flat(Infinity).filter((x) => x instanceof Node);
  const facts = nodes(parts.facts), top = nodes(parts.top), a = nodes(parts.a), b = nodes(parts.b), more = nodes(parts.more);
  // a step whose kind draws no checks of its own still shows them
  if (!["quality", "fix", "check"].includes(n.kind)) b.push(...nodes([checksSection(n.checks)]));
  // every step with times: its sub-steps as bars, in the shorter column
  const steps = n.kind === "review" ? null : stepsSection(stepsOf(n), graph);
  if (steps) (b.length < a.length ? b : a).push(steps);
  const log = logSection(parts.log || n.log);
  if (log) more.push(log);
  // THE SAME THREE PARTS FOR EVERY STEP (Areen, 21 Dec): its key numbers, what matters, and the rest folded away
  if (facts.length) root.append(h("div", "sp-facts", facts));
  if (top.length) root.append(h("div", "sp-top", top));
  if (a.length || b.length) {
    const cols = h("div", `sp-cols${!(a.length && b.length) ? " is-one" : ""}${parts.wide && !b.length ? " is-wide" : ""}`,
      a.length ? h("div", "sp-col", a) : null, b.length ? h("div", "sp-col", b) : null);
    root.append(cols);
  }
  if (more.length) {
    const d = h("details", "sp-more", h("summary", "", "Details"), h("div", "sp-more-in", more));
    d.open = n.status === "running" || !(facts.length || top.length || a.length || b.length);
    root.append(d);
  }
  if (!root.childNodes.length) root.dataset.empty = "";
  return root;
}
