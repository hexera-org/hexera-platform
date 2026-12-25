import assert from "node:assert/strict";
import test from "node:test";

import { isBounceSender, trustedFailedRecipient } from "./bounce-sender";

test("a report from the sending provider may name any recipient", () => {
  assert.equal(
    trustedFailedRecipient("mailer-daemon@googlemail.com", "Person@Example.com"),
    "person@example.com",
  );
});

test("a report from the recipient's own mail domain is accepted", () => {
  assert.equal(trustedFailedRecipient("postmaster@example.com", "person@example.com"), "person@example.com");
  assert.equal(trustedFailedRecipient("mailer-daemon@mx.example.com", "person@example.com"), "person@example.com");
});

test("a report from an unrelated domain cannot name a recipient", () => {
  assert.equal(trustedFailedRecipient("mailer-daemon@elsewhere.test", "person@example.com"), null);
  assert.equal(trustedFailedRecipient("mailer-daemon@notexample.com", "person@example.com"), null);
});

test("only a mail-system sender is treated as a bounce sender", () => {
  assert.equal(trustedFailedRecipient("someone@googlemail.com", "person@example.com"), null);
  assert.equal(trustedFailedRecipient("mailer-daemon@googlemail.com", null), null);
  assert.equal(isBounceSender("MAILER-DAEMON@googlemail.com"), true);
  assert.equal(isBounceSender("person@example.com"), false);
});
