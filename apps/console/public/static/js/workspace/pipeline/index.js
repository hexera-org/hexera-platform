// Responsibility: Plug the Pipeline view into the workspace: register its window, load its stylesheet, and feed it the
//                 chip, the study's and the workers' pushes, and the run on the page (the run box's own steps), on which
//                 a build being made reads its graph again.
// Boundaries: wiring only, through the workspace registry and the api modules; the view is in its own module.
import { css, currentPart, getContext, onContext, onPush, registerWindow, setContext } from "../registry.js";
import * as api from "../../api/workspace.js";
import { get as getState } from "../../core/state.js";
import { Stage } from "../../render/stage.js";
import { readRun } from "./live_run.js";
import { createPipelineView } from "./pipeline_view.js";
import * as picker from "../builds/picker.js";

const ICON = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" '
  + 'stroke-width="1.3" stroke-linejoin="round"><rect x="1.5" y="5.5" width="4" height="5" rx="1"/>'
  + '<rect x="10.5" y="5.5" width="4" height="5" rx="1"/><path d="M5.5 8h5" stroke-linecap="round"/></svg>';

css("/static/css/ws_tree.css");
css("/static/css/ws_pipeline.css");

const view = createPipelineView({
  api, setContext, getContext, currentPart, picker,
  run: () => ({ job: getState.jobId(), run: readRun(Stage) }),
});

registerWindow({
  id: "pipeline", label: "Pipeline", icon: ICON, order: 10,
  mount: (el, ctx) => view.mount(el, ctx),
  show: (args, ctx) => view.show(args, ctx),
  unmount: () => view.unmount(),
});

onContext((ctx) => view.onContext(ctx));
onPush("study", (m) => view.onStudy(m && m.study));
onPush("worker", (m) => view.onWorker(m));
onPush("card", (m) => {
  if (m && m.card && m.card.kind === "build") view.refreshSoon();
});
