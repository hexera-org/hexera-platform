import assert from "node:assert/strict";
import test from "node:test";

import { runTitle } from "./run-status";

test("runTitle uses the study label when the run has one", () => {
  assert.equal(runTitle({ task_label: "NACA 0012 tunnel", is_rerun: false }), "NACA 0012 tunnel");
});

test("runTitle names an unlabelled re-review instead of calling it untitled", () => {
  // A dispute creates a fresh job with no conversation linked, so its label is always null.
  // Without this every re-review in the list read as an indistinguishable "Untitled study".
  assert.equal(runTitle({ task_label: null, is_rerun: true }), "Re-review of an earlier run");
});

test("runTitle still says untitled for a genuinely unlabelled first run", () => {
  assert.equal(runTitle({ task_label: null, is_rerun: false }), "Untitled run");
});

test("runTitle is the uploaded file's name when the run has one (P-02, P-33)", () => {
  const run = { task_label: "elbow internal flow", geometry_filename: "elbow_90.step" };
  assert.equal(runTitle({ ...run, is_rerun: false }), "elbow_90.step");
  assert.equal(runTitle({ ...run, is_rerun: true }), "Re-review of elbow_90.step");
  assert.equal(runTitle({ ...run, geometry_filename: "  " }), "elbow internal flow");
});
