/* HOW THE PLAN CARD SAYS THE FLOW MEETS THE PART, FOR THE VIEWS (Areen, 22 Dec: "I can't see the far field"; 23 Dec: the arrow and
 * the box did not follow the card): the card's values - saved or being typed - are what the arrow and the box round the part are
 * drawn from (core/far_field.js). The card tells (workspace/chat/live_card.js), the views listen; neither knows the other. */
let now = null, whose = "", said = "";
const heard = new Set();

/** {axis, up, grounded, floor_mm, far} or null: what the card of the conversation `sid` says, and only of its own part. `axis` and `up`
 *  are "" and `grounded` null while they are not chosen; `floor_mm` how far the floor lies up in the part; `far` is {one_mm, upstream, downstream, sides, top}, a distance's one
 *  in mm (a body length, or 1), or null while a side is missing. */
export const cardFlow = (sid) => (now && whose === String(sid) ? now : null);

export function tellCardFlow(sid, next) {
  const key = JSON.stringify([String(sid), next || null]);
  if (key === said) return;
  said = key; now = next || null; whose = String(sid);
  heard.forEach((fn) => fn());
}

/** `fn` on every change; returns what stops it. */
export function onCardFlow(fn) { heard.add(fn); return () => heard.delete(fn); }

/** What one body length is in mm for the way the flow runs on the card now, 0 while that is not known: the reference length typed
 *  there, else the part's own along that way. */
export function bodyLength(card, edits, numOf) {
  const rows = new Map((((card && card.form) || {}).settings || []).map((r) => [r.id, r]));
  const at = (id) => (edits && edits.has(id) ? edits.get(id) : (rows.get(id) || {}).value);
  if (edits && edits.has("part.reference")) return numOf(at("part.reference")) || 0;
  const of = [rows.get("part.reference"), rows.get("domain.upstream")].find((r) => r && r.lengths_mm);
  return (of && of.lengths_mm[String(at("flow.direction") || "")[1]]) || (of ? 0 : numOf((rows.get("part.reference") || {}).value) || 0);
}

/** How far the floor lies up in the part, in mm, for the way up the card says now; 0 with none, or no ground. */
export function floorInto(card, edits) {
  const rows = new Map((((card && card.form) || {}).settings || []).map((r) => [r.id, r]));
  const at = (id) => (edits && edits.has(id) ? edits.get(id) : (rows.get(id) || {}).value);
  return at("ground") === true ? Number(((rows.get("ground") || {}).floor_mm || {})[String(at("part.up") || "")] || 0) : 0;
}

/** The flow of a card's form with the edits on screen over it; null when none goes round the part (FEA, a flow through it). A side
 *  that is missing takes the box away, never the direction with it. */
export function flowOfCard(card, edits, numOf) {
  const rows = new Map((((card && card.form) || {}).settings || []).map((r) => [r.id, r]));
  if (!rows.has("flow.direction")) return null;
  const at = (id) => (edits && edits.has(id) ? edits.get(id) : (rows.get(id) || {}).value);
  const way = (id) => (/^[+-][xyz]$/.test(String(at(id) || "")) ? String(at(id)) : "");
  const axis = way("flow.direction"), ground = at("ground"), far = {};
  for (const [k, id] of [["upstream", "upstream"], ["downstream", "downstream"], ["sides", "sides"], ["top", "top"]]) {
    const v = rows.has(`domain.${id}`) ? numOf(at(`domain.${id}`)) : null;
    if (v > 0) far[k] = v;
  }
  const one = (rows.get("domain.upstream") || {}).unit === "mm" ? 1 : bodyLength(card, edits, numOf);
  return { axis, up: way("part.up"), grounded: typeof ground === "boolean" ? ground : null, floor_mm: floorInto(card, edits),
           far: Object.keys(far).length === 4 ? { one_mm: one, ...far } : null };
}
