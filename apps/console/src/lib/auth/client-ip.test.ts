import assert from "node:assert/strict";
import test from "node:test";

import { endUserAddress } from "./client-ip";

function req(host: string, xff?: string): Request {
  const headers = new Headers({ host });
  if (xff !== undefined) headers.set("x-forwarded-for", xff);
  return new Request(`https://${host}/api/auth/callback/credentials`, { headers });
}

test("through the load balancer the caller is the second entry from the right", () => {
  assert.equal(endUserAddress(req("console.example.com", "198.51.100.7, 34.1.2.3")), "198.51.100.7");
});

test("a client-written entry to the left is never used", () => {
  assert.equal(
    endUserAddress(req("console.example.com", "10.9.9.9, 198.51.100.7, 34.1.2.3")),
    "198.51.100.7",
  );
});

test("reached directly on run.app the caller is the last entry", () => {
  assert.equal(endUserAddress(req("console-abc.a.run.app", "10.9.9.9, 198.51.100.8")), "198.51.100.8");
});

test("no header, a short chain or a non-address forwards nothing", () => {
  assert.equal(endUserAddress(req("console.example.com")), null);
  assert.equal(endUserAddress(req("console.example.com", "198.51.100.7")), null);
  assert.equal(endUserAddress(req("console.example.com", "not-an-ip, 34.1.2.3")), null);
  assert.equal(endUserAddress(null), null);
});
