# Responsibility: The review pass: the same model in a separate call with a fresh context built from the job record, that marks each locked checklist line pass or fail with its measured number, and names anything clearly broken the list missed (with where and a number).
# Boundaries: it judges only the locked lines and clearly broken things; it may not add wishes. A broken item without a
#             place and a number is dropped. When the model cannot be reached, or gives no verdict, the measured numbers
#             against their bars stand in ("by": "numbers"), and the run says so; lines its verdict left out are filled
#             from the numbers and the verdict says so ("by": "checker_part", "not_judged"). Only "by": "checker" is a
#             review (engineer/session._decided).
# Collaborates with: engineer/session.py (builds the review's input from the record and calls it on the mesh about to be delivered), engineer/prompts.py, engineer/ports.py.
from __future__ import annotations

import json
from typing import Any

from meshpipeline.engineer import acceptance as ACC
from meshpipeline.engineer import prompts as PR
from meshpipeline.engineer import tools as TL


def _found(rows: Any) -> list[dict[str, Any]]:
    """What the review found that no line covers (clearly broken, or worth a look): kept only with a place and a number. Whether the user
    asked for it is not the review's to say (engineer/asked_by)."""
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        what, where, num = str(r.get("what") or "").strip(), str(r.get("where") or "").strip(), r.get("number")
        if not what or not where or not isinstance(num, int | float) or isinstance(num, bool):
            continue
        out.append({"what": what, "where": where, "number": num, "unit": str(r.get("unit") or "")})
    return out


#: the note on a line nobody judged: the review left it out (or could not be reached) and no number measured it
NOT_MEASURED = "not judged: the review did not judge it and no measured number stands in"
#: NO ARTIFICIAL LIMITS (Areen, 16 Dec): the review looks as often as it needs and stops on a stall - a look it has
#: already taken, or one that shows nothing new; this count is only a high safety net
LOOKS = 12


def _look_key(show) -> str:
    """One look, whatever order its views were asked in: the same views asked twice are the same look."""
    try:
        return json.dumps(sorted(json.dumps(v, sort_keys=True, default=str) for v in (show or [])))
    except TypeError:
        return json.dumps(str(show))


async def honest(port, *, report: str, delivering: dict[str, Any]) -> dict[str, Any] | None:
    """THE REPORT READ BY THE REVIEW (Areen, 16 Dec: the AI judges, code passes data): the engineer's report against
    the review's own verdict on the mesh it delivers. {'honest': bool, 'why': str, 'wrong': [the ids of what it hides or
    gets wrong]}; None when the review could not be reached or did not answer."""
    messages: list[dict[str, Any]] = [{"role": "system", "content": PR.CHECKER_REPORT},
                {"role": "user", "content": "YOUR VERDICT ON THE DELIVERED MESH and its measured numbers:\n"
                 + json.dumps(delivering, indent=1, default=str) + "\n\nTHE REPORT the user is about to read:\n"
                 + report}]
    for _attempt in range(2):
        try:
            reply = await port(messages, TL.CHECKER_REPORT)
        except Exception:      # noqa: BLE001 - an unreachable review never ends the run
            return None
        if not reply.ok:
            return None
        call = next((c for c in reply.tool_calls if c.name == "report_verdict"), None)
        if call is not None:
            try:
                args = json.loads(call.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            if isinstance(args.get("honest"), bool):
                return {"honest": args["honest"], "why": str(args.get("why") or ""),
                        "wrong": [str(x) for x in args.get("wrong") or [] if str(x).strip()]}
        messages.append({"role": "assistant", "content": reply.assistant_text or None})
        messages.append({"role": "user", "content": "Answer with the report_verdict tool."})
    return None


async def judge(port, *, review: dict[str, Any], lines: list[dict[str, Any]], measured: dict[str, Any],
                look=None, pictures: list[str] | None = None, where: dict[str, str] | None = None) -> dict[str, Any]:
    """{'verdicts': {line id: bool, None when not judged}, 'notes': {id: str}, 'broken': [...], 'worth_a_look': [...], 'measured': {...}, 'summary': str,
    'by': 'checker'|'checker_part'|'numbers', 'not_judged': [ids]}. `review` is the record's facts for this build (the user's words, the plan said, the
    mesh's numbers, the worst elements, the bad spots measured on it); `lines` the locked checklist. THE REVIEW
    CHOOSES ITS OWN PICTURES (Areen, 16 Dec): `look(show)` draws the views it asks for ([data URL], {views...}) -
    it looks at least once before its verdict when it can."""
    rows = [{**ln, "measured": measured.get(ln["id"]), "inside_its_bar": ACC.within(ln, measured.get(ln["id"])),
             **({"measured_where": where[ln["id"]]} if where and ln["id"] in where else {})} for ln in lines]
    content: list[dict[str, Any]] = [{"type": "text", "text": (
        "THE JOB RECORD for this review (read from the record, not from the engineer's thread):\n"
        + json.dumps(review, indent=1, default=str)
        + "\n\nTHE LOCKED CHECKLIST with the measured numbers:\n" + json.dumps(rows, indent=1, default=str)
        + ("\n\nLook at the mesh first with look_views (the spots above, the places named, the places this part "
           "needs, a whole view or two), then give the verdict." if look is not None else ""))}]
    for url in pictures or []:
        content.append({"type": "image_url", "image_url": {"url": url}})
    messages = [{"role": "system", "content": PR.CHECKER}, {"role": "user", "content": content}]
    ids = {ln["id"] for ln in lines}
    # NOTHING MEASURED IS NOT A PASS (clean-out re-audit 8, end_to_end R3; gates.not_judged): a line the numbers stand
    # in for is True / False against its bar, and None - not judged, listed in `not_judged` - when it measured
    # nothing (a by-eye line, a value not measured)
    by_numbers = {ln["id"]: ACC.within(ln, measured.get(ln["id"])) for ln in lines}
    unmeasured = sorted(lid for lid, ok in by_numbers.items() if ok is None)
    fallback: dict[str, Any] = {
        "verdicts": by_numbers, "notes": dict.fromkeys(unmeasured, NOT_MEASURED), "broken": [], "worth_a_look": [],
        "measured": measured, "by": "numbers", **({"not_judged": unmeasured} if unmeasured else {}),
        "summary": "The review could not be reached; the measured numbers against their bars stand in."}
    looks, seen_looks, stalled, nudged = 0, set(), False, False
    for _attempt in range(3 + LOOKS):
        can_look = look is not None and looks < LOOKS and not stalled
        tools = TL.CHECKER + ([TL.CHECKER_LOOK] if can_look else [])
        try:
            reply = await port(messages, tools)
        except Exception as exc:      # noqa: BLE001 - an unreachable review never ends the run
            fallback["summary"] += f" ({type(exc).__name__})"
            return fallback
        if not reply.ok:
            return fallback
        seen = next((c for c in reply.tool_calls if c.name == "look_views"), None)
        if seen is not None and can_look:
            looks += 1
            try:
                show = json.loads(seen.arguments or "{}").get("show") or []
            except json.JSONDecodeError:
                show = []
            key = _look_key(show)
            if key in seen_looks or not show:
                # a stall: the same look again (or nothing asked) - its pictures are above; the verdict now
                stalled = True
                messages.append({"role": "assistant", "content": f"(looking at: {json.dumps(show, default=str)})"})
                messages.append({"role": "user", "content": "You have already looked at exactly that; its pictures "
                                 "are above. Give the verdict now (verdict tool, one entry per locked line)."})
                continue
            seen_looks.add(key)
            try:
                urls, got = look(show)
            except Exception as exc:      # noqa: BLE001 - a look less, never a review less
                urls, got = [], {"refused": f"the views could not be drawn ({type(exc).__name__})"}
            messages.append({"role": "assistant", "content": f"(looking at: {json.dumps(show, default=str)})"})
            messages.append({"role": "user", "content": [{"type": "text", "text": json.dumps(got, default=str)},
                                                         *[{"type": "image_url", "image_url": {"url": u}}
                                                           for u in urls]]})
            if not urls:
                # a look that drew nothing new is a stall too: no more looks, the verdict next
                stalled = True
            continue
        call = next((c for c in reply.tool_calls if c.name == "verdict"), None)
        if call is not None and look is not None and looks == 0 and not nudged and not stalled:
            nudged = True               # one nudge, then its verdict stands
            messages.append({"role": "assistant", "content": reply.assistant_text or "(verdict without a look)"})
            messages.append({"role": "user", "content": "Look at the mesh first (look_views), then the verdict."})
            continue
        if call is None:
            messages.append({"role": "assistant", "content": reply.assistant_text or None})
            messages.append({"role": "user", "content": "Answer with the verdict tool, one entry per locked line."})
            continue
        try:
            args = json.loads(call.arguments or "{}")
        except json.JSONDecodeError:
            continue
        verdicts: dict[str, bool | None] = {}
        notes: dict[str, str] = {}
        said_measured: dict[str, Any] = {}
        wrong: dict[str, Any] = {}
        for row in args.get("lines") or []:
            lid = str(row.get("id") or "")
            if lid not in ids:
                continue          # no new wishes: a line that was not locked is not part of the bar
            verdicts[lid] = bool(row.get("pass"))
            notes[lid] = str(row.get("note") or "")
            said_measured[lid] = row.get("measured")
            if str(row.get("line_is_wrong") or "").strip():
                wrong[lid] = str(row["line_is_wrong"]).strip()
        unjudged = sorted(ids - set(verdicts))
        for lid in unjudged:
            verdicts[lid] = by_numbers[lid]
            notes[lid] = (NOT_MEASURED if by_numbers[lid] is None else
                          "not judged by the review; the measured number against its bar stands in")
        # a locked line with a number is never passed against its own measurement: the number decides it
        for ln in lines:
            if ACC.within(ln, measured.get(ln["id"])) is False and verdicts.get(ln["id"]):
                verdicts[ln["id"]] = False
                notes[ln["id"]] = (notes.get(ln["id"]) or "") + " (the measured number is outside its bar)"
        # A LINE THAT MEASURES SOMETHING ELSE THAN ITS WORDS judges nothing, whichever way its number fell; the product's floor is code's own
        wrong = {ln["id"]: wrong[ln["id"]] for ln in lines if ln["id"] in wrong and not ln.get("product_floor")}
        for lid, instead in wrong.items():
            verdicts[lid] = None
            notes[lid] = f"the line is written wrongly: it measures {instead}. Write it anew with correct_checklist"
        return {"verdicts": verdicts, "notes": notes, "broken": _found(args.get("broken")), "worth_a_look": _found(args.get("worth_a_look")),
                "measured": measured,
                "checker_said": said_measured, **({"lines_wrong": sorted(wrong)} if wrong else {}), "summary": str(args.get("summary") or ""),
                # (a verdict that left lines out is the checker's on the rest only: never the whole review)
                "by": "checker_part" if unjudged else "checker", **({"not_judged": unjudged} if unjudged else {})}
    # (reached, but no verdict came in all its tries: said as that, not as "could not be reached")
    fallback["summary"] = "The review gave no verdict; the measured numbers against their bars stand in."
    return fallback
