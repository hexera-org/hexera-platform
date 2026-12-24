// Responsibility: Pin the console's security headers and page CSP (pen test C-01..C-04).
// Boundaries: pure functions only.
import assert from "node:assert/strict";
import test from "node:test";

import { ENFORCED_CSP, STATIC_SECURITY_HEADERS, newNonce, originOf, pageCsp } from "./csp";

const header = (name: string) => STATIC_SECURITY_HEADERS.find((h) => h.key.toLowerCase() === name.toLowerCase())?.value;

test("every response carries the static security headers the pen test found missing", () => {
  assert.equal(header("x-content-type-options"), "nosniff");
  assert.equal(header("x-frame-options"), "DENY");
  assert.equal(header("referrer-policy"), "strict-origin-when-cross-origin");
  assert.equal(header("strict-transport-security"), "max-age=31536000; includeSubDomains");
  assert.match(header("permissions-policy") ?? "", /camera=\(\)/);
  assert.equal(header("content-security-policy"), ENFORCED_CSP);
  assert.match(ENFORCED_CSP, /frame-ancestors 'none'/);
  assert.match(ENFORCED_CSP, /object-src 'none'/);
});

test("the page policy allows no inline script without the nonce", () => {
  const csp = pageCsp({ nonce: "abc", apiBaseUrl: "https://api.example.com/x", firebaseAuthDomain: "p.firebaseapp.com" });
  const script = csp.split("; ").find((d) => d.startsWith("script-src ")) ?? "";
  assert.match(script, /'nonce-abc'/);
  assert.doesNotMatch(script, /unsafe-inline|unsafe-eval/);
  assert.match(csp, /default-src 'self'/);
  assert.match(csp, /connect-src [^;]*https:\/\/api\.example\.com [^;]*wss:\/\/api\.example\.com/);
  assert.match(csp, /frame-src [^;]*https:\/\/p\.firebaseapp\.com/);
  assert.match(csp, /frame-ancestors 'none'/);
});

test("dev adds eval for fast refresh; a junk API URL adds nothing", () => {
  assert.match(pageCsp({ nonce: "n", dev: true }), /'unsafe-eval'/);
  assert.equal(originOf("javascript:alert(1)"), null);
  assert.equal(originOf("not a url"), null);
  assert.doesNotMatch(pageCsp({ nonce: "n", apiBaseUrl: "javascript:alert(1)" }), /javascript/);
});

test("a nonce is fresh and long enough", () => {
  const a = newNonce();
  assert.notEqual(a, newNonce());
  assert.ok(Buffer.from(a, "base64").length === 16);
});
