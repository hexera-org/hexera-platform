// Responsibility: STUB (owned by the stage-render slice, which replaces this file): the part at each stage of a build,
//                 drawn from its real geometry with one camera shared by every stage of the build.
// Boundaries: the Pipeline view calls only these two functions. Until the real module lands this draws nothing, so the
//             view shows empty slots, never a fake picture.

/** Small pictures per node: resolves Map<nodeId, {el: HTMLElement, bounds}>. The stub has none. */
export async function stagePictures(graph, opts) { // eslint-disable-line no-unused-vars
  return new Map();
}

/** The large stage stack for the selected step drawn into `host` (selected stage forward, others dim behind).
 *  Returns {dispose()}. The stub draws nothing. */
export function stageStack(graph, nodeId, host, opts) { // eslint-disable-line no-unused-vars
  return { dispose() {} };
}
