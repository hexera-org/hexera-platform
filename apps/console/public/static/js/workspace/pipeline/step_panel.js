// Responsibility: STUB (owned by the step-panel slice, which replaces this file): the side content under the stage stack
//                 for one step - why this tool, its sub-steps with bars, in and out, its log.
// Boundaries: the Pipeline view calls only stepPanel. The stub returns an empty element.

/** The step's panel for `node` of `graph`. */
export function stepPanel(node, graph, opts) { // eslint-disable-line no-unused-vars
  const el = document.createElement("div");
  el.className = "wpl-step-panel";
  return el;
}
