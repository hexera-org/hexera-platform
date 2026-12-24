import assert from "node:assert/strict";
import test from "node:test";

import { FirebaseConfigScript } from "./config-script";

test("the sign-in configuration script carries the request's nonce, so the page policy lets it run", () => {
  const names = ["NEXT_PUBLIC_FIREBASE_API_KEY", "NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN", "NEXT_PUBLIC_FIREBASE_PROJECT_ID"];
  const before = names.map((n) => process.env[n]);
  names.forEach((n) => { process.env[n] = "x"; });
  try {
    assert.equal(FirebaseConfigScript({ nonce: "abc" })?.props.nonce, "abc");
  } finally {
    names.forEach((n, i) => { if (before[i] === undefined) delete process.env[n]; else process.env[n] = before[i]; });
  }
});
