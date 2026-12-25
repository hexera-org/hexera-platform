import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import {
  CHANNELS,
  DEFAULT_CONSOLE_URL,
  isArtifactDownloadUrl,
  isInAppNavigation,
  isSafeExternalUrl,
  resolveConsoleUrl,
  resolveDeepLink,
} from "./config.ts";

describe("CHANNELS", () => {
  it("shares no name, id, address or link scheme between dev and prod", () => {
    for (const key of ["appName", "appUserModelId", "consoleUrl", "protocolScheme"] as const) {
      assert.notEqual(CHANNELS.dev[key], CHANNELS.prod[key], key);
    }
  });

  it("matches the installer configuration of each channel", () => {
    for (const [channel, file] of [
      ["prod", "../electron-builder.yml"],
      ["dev", "../electron-builder.dev.yml"],
    ] as const) {
      const lines = readFileSync(new URL(file, import.meta.url), "utf8")
        .split(/\r?\n/)
        .map((line) => line.trim());
      assert.ok(lines.includes(`appId: ${CHANNELS[channel].appUserModelId}`), `${channel} appId`);
      assert.ok(lines.includes(`productName: ${CHANNELS[channel].appName}`), `${channel} name`);
      assert.ok(lines.includes(`- ${CHANNELS[channel].protocolScheme}`), `${channel} scheme`);
    }
  });
});

describe("resolveConsoleUrl", () => {
  it("opens the dev console by default in the dev app", () => {
    assert.equal(resolveConsoleUrl({}, CHANNELS.dev.consoleUrl).origin, "https://dev.console.hexera.ai");
  });

  it("defaults to console.hexera.ai", () => {
    assert.equal(resolveConsoleUrl({}).origin, DEFAULT_CONSOLE_URL);
  });

  it("honours HEXERA_DESKTOP_URL when set to http or https", () => {
    const url = resolveConsoleUrl({ HEXERA_DESKTOP_URL: "http://localhost:3000/runs" });
    assert.equal(url.toString(), "http://localhost:3000/runs");
  });

  it("rejects non-http protocols", () => {
    assert.throws(
      () => resolveConsoleUrl({ HEXERA_DESKTOP_URL: "file:///etc/passwd" }),
      /must use http or https/,
    );
  });
});

describe("isInAppNavigation", () => {
  const origin = "https://console.hexera.ai";

  it("allows same-origin routes and auth providers", () => {
    assert.equal(isInAppNavigation("https://console.hexera.ai/runs?job=123", origin), true);
    assert.equal(isInAppNavigation("https://hexera-prod.firebaseapp.com/__/auth/handler", origin), true);
    assert.equal(isInAppNavigation("https://accounts.google.com/o/oauth2/auth", origin), true);
    assert.equal(isInAppNavigation("blob:https://console.hexera.ai/abc", origin), true);
  });

  it("sends external websites and unsafe schemes out of the app window", () => {
    assert.equal(isInAppNavigation("https://hexera.ai/pricing", origin), false);
    assert.equal(isInAppNavigation("https://checkout.stripe.com/c/pay/cs_test", origin), false);
    assert.equal(isInAppNavigation("file:///tmp/test.html", origin), false);
    assert.equal(isInAppNavigation("not-a-url", origin), false);
  });
});

describe("isArtifactDownloadUrl", () => {
  it("recognises signed GCS artifact download URLs", () => {
    assert.equal(
      isArtifactDownloadUrl("https://storage.googleapis.com/prod-artifacts/mesh.vtp?X-Goog-Signature=abc"),
      true,
    );
    assert.equal(
      isArtifactDownloadUrl("https://prod-artifacts.storage.googleapis.com/mesh.vtp"),
      true,
    );
    assert.equal(isArtifactDownloadUrl("http://storage.googleapis.com/mesh.vtp"), false);
    assert.equal(isArtifactDownloadUrl("https://hexera.ai/pricing"), false);
  });
});

describe("isSafeExternalUrl", () => {
  it("allows http, https, and mailto only", () => {
    assert.equal(isSafeExternalUrl("https://hexera.ai"), true);
    assert.equal(isSafeExternalUrl("mailto:support@hexera.ai"), true);
    assert.equal(isSafeExternalUrl("file:///etc/passwd"), false);
    assert.equal(isSafeExternalUrl("javascript:alert(1)"), false);
  });
});

describe("resolveDeepLink", () => {
  const consoleUrl = new URL("https://console.hexera.ai");

  it("maps hexera:// links onto the configured console origin", () => {
    assert.equal(
      resolveDeepLink("hexera://runs?job=abc-123", consoleUrl),
      "https://console.hexera.ai/runs?job=abc-123",
    );
    assert.equal(
      resolveDeepLink("hexera://settings/billing", consoleUrl),
      "https://console.hexera.ai/settings/billing",
    );
  });

  it("ignores non-hexera URLs", () => {
    assert.equal(resolveDeepLink("https://console.hexera.ai/runs", consoleUrl), null);
    assert.equal(resolveDeepLink("not a url", consoleUrl), null);
  });
});
