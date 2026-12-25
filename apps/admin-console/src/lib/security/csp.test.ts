// Responsibility: Pin the admin console's security headers and page CSP (pen test C-01..C-04).
// Boundaries: pure functions only.
import assert from "node:assert/strict";
import test from "node:test";

import { ENFORCED_CSP, STATIC_SECURITY_HEADERS, pageCsp } from "./csp";

const header = (name: string) => STATIC_SECURITY_HEADERS.find((h) => h.key.toLowerCase() === name.toLowerCase())?.value;

test("every admin response carries the static security headers", () => {
  assert.equal(header("x-content-type-options"), "nosniff");
  assert.equal(header("x-frame-options"), "DENY");
  assert.equal(header("strict-transport-security"), "max-age=31536000; includeSubDomains");
  assert.equal(header("referrer-policy"), "strict-origin-when-cross-origin");
  assert.equal(header("content-security-policy"), ENFORCED_CSP);
});

test("the admin page policy allows no inline script without the nonce", () => {
  const csp = pageCsp({ nonce: "abc" });
  assert.match(csp, /script-src 'self' 'nonce-abc'(;|$)/);
  assert.doesNotMatch(csp, /unsafe-inline'[^;]*;?\s*$|script-src[^;]*unsafe-inline/);
  assert.match(csp, /frame-ancestors 'none'/);
});
