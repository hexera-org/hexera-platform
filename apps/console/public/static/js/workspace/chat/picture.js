// Responsibility: A PICTURE OPUS DREW AND POSTED (engineer/ws_tools/pictures, brief item 6, mockups d_chat_plot and
//   d_chat_render): the image sits in the reply as in any chat - no frame, no rows, no buttons around it. Opus's caption
//   is its alt text (and its hover title). A click (or Enter) opens it full size over the page; a click anywhere, Esc
//   or the close mark closes it. While it loads, its place is held quietly; one that cannot be loaded says so in one
//   faint line, never a red box.
// Owns: renderPicture(el, card) (the card kind "picture"), openFull(url, caption) / closeFull() (the full-size view).
// Boundaries: it shows the url the card carries (GET /api/v1/parts/{sid}/pictures/{name}.png, behind the part's
//   tenant check) and nothing else: no fetch of its own, no number of its own. Styles in css/ws_chat.css.
// Collaborates with: workspace/chat/index.js (registers the kind), workspace/registry.drawCard (live and on a reload).

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
/** what the full view and a failed picture say */
export const WORDS = { failed: "The picture could not be loaded.", open: "Open the picture full size", close: "Close" };

/** The picture a `picture` card carries ({url, caption}), or null. */
export function pictureOf(card) {
  const p = (card && Array.isArray(card.pictures) ? card.pictures : [])[0];
  if (!p || !p.url) return null;
  return { url: String(p.url), caption: String(p.caption || card.title || "").trim() };
}

/** Draw the card: the image alone. A card with no picture draws nothing. */
export function renderPicture(el, card) {
  const p = pictureOf(card);
  el.dataset.picture = "";
  if (!p) { el.innerHTML = ""; el.dataset.pictureState = "none"; return; }
  // the same picture drawn again (a replaced card, a reload) keeps the image it has
  const had = el.querySelector(":scope > .wsx-pic img");
  if (had && had.getAttribute("src") === p.url) return;
  el.dataset.pictureState = "loading";
  el.innerHTML = `<button type="button" class="wsx-pic" aria-label="${esc(WORDS.open)}">`
    + `<img src="${esc(p.url)}" alt="${esc(p.caption)}" title="${esc(p.caption)}" decoding="async"></button>`;
  const img = el.querySelector("img"), btn = el.querySelector("button");
  const shown = () => { el.dataset.pictureState = "shown"; };
  const failed = () => {
    el.dataset.pictureState = "failed";
    el.innerHTML = `<p class="wsx-pic-failed">${esc(WORDS.failed)}</p>`;
  };
  img.addEventListener("load", () => (img.naturalWidth > 0 ? shown() : failed()), { once: true });
  img.addEventListener("error", failed, { once: true });
  if (img.complete && img.naturalWidth > 0) shown();
  btn.addEventListener("click", (ev) => { ev.preventDefault(); openFull(p.url, p.caption, btn); });
}

/* ------------------------------------------------------------------ full size */
let _full = null;

/** Open the picture full size over the page (one at a time). Focus goes back to `from` when it closes. */
export function openFull(url, caption, from = null) {
  closeFull();
  const box = document.createElement("div");
  box.className = "wsx-pic-full";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  box.setAttribute("aria-label", caption || "Picture");
  box.tabIndex = -1;
  box.innerHTML = `<button type="button" class="wsx-pic-close" aria-label="${esc(WORDS.close)}">×</button>`
    + `<figure><img src="${esc(url)}" alt="${esc(caption)}">`
    + (caption ? `<figcaption>${esc(caption)}</figcaption>` : "") + "</figure>";
  const key = (ev) => { if (ev.key === "Escape") { ev.stopPropagation(); closeFull(); } };
  box.addEventListener("click", () => closeFull());
  document.addEventListener("keydown", key, true);
  document.body.appendChild(box);
  _full = { box, key, from };
  box.focus({ preventScroll: true });
  return box;
}

export function closeFull() {
  if (!_full) return;
  const { box, key, from } = _full;
  _full = null;
  document.removeEventListener("keydown", key, true);
  box.remove();
  if (from && from.isConnected) from.focus({ preventScroll: true });
}
