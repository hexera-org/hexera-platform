import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";

import {
  DEFAULT_WINDOW_STATE,
  MAX_ZOOM_FACTOR,
  MIN_WINDOW_HEIGHT,
  MIN_WINDOW_WIDTH,
  MIN_ZOOM_FACTOR,
  defaultZoomFactorForDisplay,
  loadWindowState,
  sanitizeWindowState,
  saveWindowState,
} from "./window-state.ts";

describe("sanitizeWindowState", () => {
  it("falls back to defaults for invalid input", () => {
    assert.deepEqual(sanitizeWindowState(null), DEFAULT_WINDOW_STATE);
    assert.deepEqual(sanitizeWindowState("bad"), DEFAULT_WINDOW_STATE);
  });

  it("clamps below minimum dimensions and drops partial coordinates", () => {
    assert.deepEqual(sanitizeWindowState({ width: 400, height: 200, x: 50, isMaximized: true }), {
      width: MIN_WINDOW_WIDTH,
      height: MIN_WINDOW_HEIGHT,
      isMaximized: true,
    });
  });

  it("preserves valid coordinates and clamps zoomFactor", () => {
    assert.deepEqual(
      sanitizeWindowState({ width: 1600, height: 1000, x: 100, y: 80, zoomFactor: 1.25 }),
      {
        width: 1600,
        height: 1000,
        x: 100,
        y: 80,
        isMaximized: false,
        zoomFactor: 1.25,
      },
    );
    assert.equal(sanitizeWindowState({ zoomFactor: 0.1 }).zoomFactor, MIN_ZOOM_FACTOR);
    assert.equal(sanitizeWindowState({ zoomFactor: 9 }).zoomFactor, MAX_ZOOM_FACTOR);
  });
});

describe("defaultZoomFactorForDisplay", () => {
  it("scales up on large displays and stays 1.0 on laptop widths", () => {
    assert.equal(defaultZoomFactorForDisplay(1512), 1.0);
    assert.equal(defaultZoomFactorForDisplay(1920), 1.15);
    assert.equal(defaultZoomFactorForDisplay(2560), 1.25);
  });
});

describe("window state persistence", () => {
  it("round-trips state to disk", () => {
    const dir = mkdtempSync(path.join(os.tmpdir(), "hexera-desktop-test-"));
    try {
      const file = path.join(dir, "window-state.json");
      saveWindowState(file, {
        width: 1280,
        height: 800,
        x: 40,
        y: 60,
        isMaximized: false,
        zoomFactor: 1.15,
      });
      assert.deepEqual(loadWindowState(file), {
        width: 1280,
        height: 800,
        x: 40,
        y: 60,
        isMaximized: false,
        zoomFactor: 1.15,
      });
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
