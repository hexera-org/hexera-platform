// Responsibility: Boot the page on the browser tests' demo part (?mock=1): the workspace API answered by
//                 mock_workspace.js first, then the page's own entry modules, then the part's stored conversation and
//                 its best build in the Viewer (html[data-ws-demo="ready"] once it is all there).
// Boundaries: A TEST FIXTURE. tests/ui/conftest.py serves the /ui shell on ?mock=1 with this one module in place of the
//             page's entry scripts (main.js, shell/refit.js, core/press.js), which it imports in the same order once
//             the shim is in. It reads the frame only through its debug handle (globalThis._wsdbg).
import { ready } from "./mock_workspace.js";

const $ = (id) => document.getElementById(id);
async function until(test, ms = 8000) {
  const t0 = Date.now();
  while (!test()) { if (Date.now() - t0 > ms) return false; await new Promise((r) => setTimeout(r, 40)); }
  return true;
}

const part = await ready;
await import("../main.js");
await import("../shell/refit.js");
await import("../core/press.js");
if (part) bootDemo(part);

async function bootDemo(part) {
  await until(() => $("cc") || ($("stage") && $("stage").children.length));
  const [{ getChatHistory }, { Stage }, { intakeOrder }, { resumeSession }] = await Promise.all([
    import("./endpoints.js"), import("../render/stage.js"), import("../core/conversation.js"),
    import("../shell/composer.js")]);
  // the stored conversation is drawn once every package is in, so its cards and step lines are theirs
  const [h] = await Promise.all([getChatHistory(part.session).catch(() => null),
    import("../workspace/plugins.js").then((m) => m.loaded, () => [])]);
  if (!h) return;
  Stage.clearEmpty();
  for (const it of intakeOrder(h.messages)) Stage.chat(it.role, it.text, undefined, it.msg ? { msg: it.msg } : null);
  resumeSession(part.session, h, { watch: false });
  // the demo part is a part on screen from the start: its records are read now, not when the work area opens
  await until(() => !!globalThis._wsdbg);
  const W = globalThis._wsdbg, ws = W.state();
  await until(() => ws.sid === part.session);
  const asked = !!ws.viewArgs;   // a build asked for in the Viewer while the demo loaded is the one shown
  await (ws.loading || W.load());
  await until(() => ws.builds);
  const best = (part.study && part.study.best && part.study.best.build) || 14;
  if (!asked && !ws.viewAsked && !ws.viewArgs) await W.showBuild(best, { chip: false, bring: false });
  document.documentElement.dataset.wsDemo = "ready";
}
