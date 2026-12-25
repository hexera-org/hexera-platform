// Responsibility: Pin the console's shared HTML escaper (public/static/js/core/format.js esc) as safe inside quoted
//                 attributes, not only text: pen test C-07/A-02 broke out of aria-label/title with a project title.
// Boundaries: pure function only - the module is plain ESM with no DOM.
import assert from "node:assert/strict";
import test from "node:test";

type Format = { esc: (s: unknown) => string };

const STATIC = new URL("../../../public/static/", import.meta.url);
const load = async (): Promise<Format> => (await import(new URL("js/core/format.js", STATIC).href)) as Format;

test("esc escapes the five HTML-significant characters", async () => {
  const { esc } = await load();
  assert.equal(esc(`&<>"'`), "&amp;&lt;&gt;&quot;&#39;");
});

test("a project title cannot close a double- or single-quoted attribute", async () => {
  const { esc } = await load();
  const title = `x" autofocus onfocus="alert(document.domain)" data-x="`;
  const html = `<a title="${esc(title)}" aria-label='${esc("it's " + title)}'>`;
  assert.ok(!html.includes(`" autofocus`), html);
  assert.ok(!/onfocus="/.test(html), html);
  assert.equal((html.match(/"/g) ?? []).length, 2);
  assert.equal((html.match(/'/g) ?? []).length, 2);
});

test("esc does not double-escape through the attr() wrappers and keeps plain text unchanged", async () => {
  const { esc } = await load();
  assert.equal(esc("Bracket 5 mm").replace(/"/g, "&quot;"), "Bracket 5 mm");
  assert.equal(esc('a"b').replace(/"/g, "&quot;"), "a&quot;b");
  assert.equal(esc(42), "42");
});
