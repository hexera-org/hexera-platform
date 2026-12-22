/* THE PLAN CARD'S FAR FIELD, FOR THE PART'S VIEW (Areen, 22 Dec: "I can't see the far field"): the numbers on the card -
 * saved or being typed - are what the box round the part is drawn from (viewer/geometry_stage.js). The card tells
 * (workspace/chat/live_card.js), the view listens; neither knows the other. */
let now = null, whose = "", said = "";
const heard = new Set();

/** {axis, grounded, lengths (margins in body lengths, else mm), upstream, downstream, sides, top, bottom} or null.
 *  Only the card of the conversation `sid` answers for its part. */
export const cardFlow = (sid) => (now && whose === String(sid) ? now : null);

export function tellCardFlow(sid, next) {
  const key = JSON.stringify([String(sid), next || null]);
  if (key === said) return;
  said = key; now = next || null; whose = String(sid);
  heard.forEach((fn) => fn());
}

/** `fn` on every change; returns what stops it. */
export function onCardFlow(fn) { heard.add(fn); return () => heard.delete(fn); }

/** The far field of a card's form with the edits on screen over it; null when the plan has none (FEA, flow through). */
export function flowOfCard(card, edits, numOf) {
  const rows = new Map((((card && card.form) || {}).settings || []).map((r) => [r.id, r]));
  const at = (id) => (edits && edits.has(id) ? edits.get(id) : (rows.get(id) || {}).value);
  const m = {};
  for (const k of ["upstream", "downstream", "sides", "top", "bottom"]) {
    const v = rows.has(`domain.${k}`) ? numOf(at(`domain.${k}`)) : null;
    if (v > 0) m[k] = v;
  }
  if (!(m.upstream && m.downstream && m.sides && (m.top || m.bottom))) return null;
  return { axis: String(at("flow.direction") || "+x"), grounded: at("ground") === true,
           lengths: (rows.get("domain.upstream").unit || "") !== "mm", ...m };
}
