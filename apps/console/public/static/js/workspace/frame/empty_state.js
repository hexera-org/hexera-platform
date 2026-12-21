// Responsibility: The empty state's asks (F1, 4.2): a title and three examples of what to say, in the
//                 conversation of a new part, over the chat box.
// Boundaries: markup only, before upload: the examples are fixed display text (nothing is sent from them). Nothing
//             here is a second place to type.
import { esc } from "../../core/format.js";

export const FIXED_ASKS = [
  "FEA mesh, 2 mm on the bolt holes, second-order tets.",
  "External CFD at 40 m/s, y+ about 1 on the wing, under 20 M cells.",
  "Try three base sizes and show me cells against worst shape.",
];

export function emptyAsksHtml() {
  return `<div class="ws-empty" id="ws-empty">`
    + `<h2 class="ws-empty-title">Mesh your part</h2>`
    + `<p class="ws-empty-lead">Say what you need. For example:</p>`
    + `<ul class="ws-empty-asks">${FIXED_ASKS.map((a) => `<li>“${esc(a)}”</li>`).join("")}</ul></div>`;
}
