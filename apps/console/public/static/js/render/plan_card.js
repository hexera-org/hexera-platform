// Responsibility: The plan card's mesh rows in plain words (what the mesh is made of, how fine, how many) and which of
//   the card's checks a user can act on.
// Boundaries: pure - the brief (application/intake_brief.build_brief) in, rows out; no DOM, no network.
// Collaborates with: render/stage.js (Stage.brief draws the card), render/run_progress.js (countWords).
import { countWords } from "./run_progress.js";

/* THE CHECKS THAT ARE PLUMBING, not the user's plan (live walk 3 Dec, A2 / R-17: "Dimensionality 3D is supported",
   "Submission authorized for dispatch"): shown only when they did not pass. The submission is never a line of the
   plan - before Proceed it is always "not yet". */
const INTERNAL = new Set(["requirements_captured", "dimensionality_known", "boundary_names_unique"]);

/** The card's checks worth a line: [{label, status, detail}]. A boundary check that passed is said by the boundary
 *  rows themselves, so it goes too when the card lists them. */
export function cardChecks(b = {}) {
  const listed = (b.boundary_assignments || []).length > 0;
  return (b.checks || []).filter((c) => {
    if (c.id === "submission_authorized") return false;
    if (c.status !== "pass") return true;
    return !(INTERNAL.has(c.id) || (listed && c.id === "boundary_roles_valid"));
  });
}

const mm = (v) => `${Number(Number(v).toPrecision(3))} mm`;

/** The mesh rows of the plan card: [[label, value]] - the elements, the base size, the finest size and the planned
 *  count, each only when the brief carries it. The plan comes from the server with the card (`b.mesh_plan`:
 *  {elements, base_size_mm, base_size_why, finest_size_mm, planned, noun}). The elements are only what the plan names:
 *  none is made up from the element order (a "hex mesh" plan once read "Tetrahedra, 10-node", application/model_spec). */
export function planRows(b = {}) {
  const p = (b && b.mesh_plan) || {};
  const out = [];
  if (p.elements) out.push(["Elements", String(p.elements)]);
  if (Number(p.base_size_mm) > 0)
    out.push(["Base size", mm(p.base_size_mm) + (p.base_size_why ? `: ${p.base_size_why}` : "")]);
  if (Number(p.finest_size_mm) > 0) out.push(["Finest size", mm(p.finest_size_mm)]);
  if (Number(p.planned) > 0)
    out.push(["Planned", `about ${countWords(Number(p.planned))} ${p.noun || (b.purpose === "structural" ? "elements" : "cells")}`]);
  /* PLAN-fea-45: the walls the size typed holds under 2 elements through - a warning before Proceed */
  if (p.thin_walls) out.push(["Thin walls", String(p.thin_walls)]);
  return out;
}
