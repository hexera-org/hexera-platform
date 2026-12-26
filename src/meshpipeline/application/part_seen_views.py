# Responsibility: THE PART'S VIEWS AND THE LOOK'S WORDS (CHAT-llm9), as plain data: which of the scout's pictures are
#   looked at, the scout's measured facts said for the vision call, and the model's answer kept in the stored shape.
#   Text moved out of application/part_seen.py unchanged, which imports it back.
# Boundaries: pure - no store, no session, no model.
# Collaborates with: application/part_seen.py (after_scout, look_now, view_urls), agents/intake/reply_writer.py
#   (_has_pictures), rust/part-seen-views-rs (the port).
"""The part's views and the look's words (moved out of part_seen.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

#: the views looked at, in the order they are preferred (the plain numbered views before the translucent named one)
VIEWS = ("iso", "front", "side", "top", "overview")
MAX_VIEWS = 4


def pick_views(snapshots: Sequence[Mapping] | None, limit: int = MAX_VIEWS) -> list[dict]:
    """The views looked at: iso, then front / side / top, then the overview - at most `limit`. Pure."""
    by_name = {str(s.get("name")): dict(s) for s in snapshots or () if isinstance(s, Mapping) and s.get("object_key")}
    return [by_name[n] for n in VIEWS if n in by_name][:limit]


def facts_text(facts: Mapping, bodies: Sequence[Mapping] = ()) -> str:
    """The scout's measured facts, said for the vision call. Pure."""
    lines = []
    size = facts.get("size_mm")
    if isinstance(size, (list, tuple)) and len(size) == 3:
        try:
            lines.append("Overall size: " + " x ".join(f"{float(v):.4g}" for v in size)
                         + " mm (in the unit the file declares; sometimes that unit is wrong).")
        except (TypeError, ValueError):
            pass
    if facts.get("read_as") == "mesh":
        lines.append("The file is a triangle mesh, so the measurements are close, not exact.")
    rows = [b for b in bodies or () if isinstance(b, Mapping)]
    if rows:
        lines.append(f"Bodies: {len(rows)}.")
        for b in rows[:6]:
            bits = [str(b.get("name") or "a body")]
            try:
                if b.get("size_mm"):
                    bits.append("size " + " x ".join(f"{float(v):.4g}" for v in b["size_mm"]) + " mm")
                for h in list(b.get("holes") or ())[:4]:
                    if isinstance(h, Mapping) and h.get("diameter_mm"):
                        bits.append(f"{h.get('count') or 1} hole(s) of {float(h['diameter_mm']):.3g} mm")
            except (TypeError, ValueError):
                pass
            lines.append("  - " + ", ".join(bits))
    openings = [o for o in facts.get("openings") or () if isinstance(o, Mapping)]
    if openings:
        lines.append(f"The measuring step found {len(openings)} opening(s) (numbered stickers in the pictures).")
    if facts.get("part_name"):
        lines.append(f"The file names the part: {str(facts['part_name'])[:80]}.")
    lines.append("Axis marker in every picture: red +X, green +Y, blue +Z.")
    return "\n".join(lines)


def sanitized(answer: Any) -> dict | None:
    """The model's answer, kept only in the stored shape. None when it holds no summary. Pure."""
    if not isinstance(answer, Mapping):
        return None
    summary = str(answer.get("summary") or "").strip()
    if not summary:
        return None

    def _list(v: Any, n: int) -> list[str]:
        return [str(x).strip()[:160] for x in (v if isinstance(v, (list, tuple)) else ()) if str(x).strip()][:n]
    try:
        conf = min(1.0, max(0.0, float(answer.get("confidence") or 0.0)))
    except (TypeError, ValueError):
        conf = 0.0
    return {"summary": summary[:300], "features": _list(answer.get("features"), 12),
            "likely_use": _list(answer.get("likely_use"), 6), "confidence": round(conf, 2)}


__all__ = ["MAX_VIEWS", "VIEWS", "facts_text", "pick_views", "sanitized"]
