// Responsibility: Say a duration and a progress fraction the way every live line on the page does (the run's box and
// its repair lane: render/run_progress.js, render/stage.js).
// Boundaries: pure words and widths. The part check draws nothing in the conversation (DESIGN "Chat content", 20 Dec):
// its reading status is the part panel's and the live card's.

/** 14 s, 2 min 5 s, 12 min - the server's own words for a duration (duration_words). */
export function durationWords(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60), r = s % 60;
  return r && m < 10 ? `${m} min ${r} s` : `${m} min`;
}

/** The served fraction as a width, or "" when there is none to draw. A progress a caller sent
 *  outside 0..1 is clamped rather than dropped: an overshooting mesh must read as full, never as
 *  a bar that has run off its track. */
export function barWidth(progress) {
  if (progress == null) return "";
  const v = Number(progress);
  if (!Number.isFinite(v)) return "";
  return `${(Math.max(0, Math.min(1, v)) * 100).toFixed(1)}%`;
}
