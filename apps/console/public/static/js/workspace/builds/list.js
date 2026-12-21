// Responsibility: Draw a part's Builds list (F3) as the one build picker's list (builds/picker.js): Build 1, 2, 3 in
//                 start order, each a single mesh, a family or a mesh study, a family's or study's meshes inside it,
//                 each with its tick box (the ticks Compare shows), its status and its count.
// Boundaries: DOM for the list only, through picker.js; the ticks are the picker's one shared state. A name's click goes
//             out through onShow(ledger number).
import { groupBuilds, renderList } from "./picker.js";

/** Draw the list into `host`. `opts`: {builds, studies, shown, open: Set (folds opened, kept by the caller), onShow(n),
 *  nameTitle (listHtml's)}. */
export function renderBuilds(host, opts = {}) {
  const builds = opts.builds || [];
  let head = host.querySelector(":scope > .bl > .bl-head"), body = host.querySelector(":scope > .bl > .bl-body");
  if (!head || !body) {
    host.innerHTML = `<div class="bl"><div class="bl-head"><span class="bl-title">Builds</span></div><div class="bl-body"></div></div>`;
    head = host.querySelector(".bl-head"); body = host.querySelector(".bl-body");
  }
  const groups = groupBuilds(builds, opts.studies || []);
  head.querySelector(".bl-title").textContent = "Builds";
  renderList(body, { groups, shown: opts.shown, open: opts.open, onShow: opts.onShow, nameTitle: opts.nameTitle });
}
