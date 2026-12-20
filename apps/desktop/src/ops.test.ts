import assert from "node:assert/strict";
import test from "node:test";

import {
  desktopCssForPlatform,
  detectCompletedTransitions,
  formatRunTitle,
  isRunActive,
  type OpsRun,
} from "./ops.ts";

const sampleRuns: OpsRun[] = [
  { id: "run-active-1", status: "running", task_label: "impeller.step", created_at: "2026-12-19T00:00:00Z" },
  { id: "run-done-1", status: "succeeded", task_label: "bracket.step", created_at: "2026-12-18T23:00:00Z" },
  { id: "run-fail-1", status: "failed", task_label: null, is_rerun: true, created_at: "2026-12-18T21:00:00Z" },
];

test("isRunActive identifies in-progress statuses", () => {
  assert.equal(isRunActive("running"), true);
  assert.equal(isRunActive("pending_review"), true);
  assert.equal(isRunActive("succeeded"), false);
  assert.equal(isRunActive("failed"), false);
});

test("formatRunTitle uses task_label or short id and appends rerun tag", () => {
  assert.equal(formatRunTitle(sampleRuns[0]), "impeller.step");
  assert.equal(formatRunTitle(sampleRuns[2]), "Run run-fail (rerun)");
});

test("detectCompletedTransitions notifies only when an active run finishes", () => {
  assert.deepEqual(detectCompletedTransitions([], sampleRuns), []);

  const updated: OpsRun[] = [
    { ...sampleRuns[0], status: "succeeded" },
    sampleRuns[1],
    sampleRuns[2],
  ];
  const transitions = detectCompletedTransitions(sampleRuns, updated);
  assert.equal(transitions.length, 1);
  assert.equal(transitions[0].run.id, "run-active-1");
  assert.equal(transitions[0].outcome, "succeeded");
});

test("desktopCssForPlatform hides web auth navbar and preserves Hexera sidebar", () => {
  const macCss = desktopCssForPlatform("darwin");
  assert.match(macCss, /header\.nav\s*\{[\s\S]*display:\s*none/);
  assert.match(macCss, /\.sidebar\s*\{[\s\S]*padding-top:\s*2\.75rem/);
  assert.doesNotMatch(macCss, /aside\.sidebar[\s\S]*display:\s*none/);

  const winCss = desktopCssForPlatform("win32");
  assert.match(winCss, /padding-right:\s*9rem/);
});
