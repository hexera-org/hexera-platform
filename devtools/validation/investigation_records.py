# Responsibility: READ A STORED v3 INVESTIGATION RECORD BACK as the two rows the corpus tools print:
#                 a per-region OUTCOME ROW ("how it ended, and why no package") and a judged
#                 package's REVIEW, prose-free.
# Owns: nothing new. These are the pure readers of cad/repair/investigation_trace.py as it stood
#       before #628 (c79ce22e5) removed the v3 investigator. Only devtools still reads v3 records
#       (repair_corpus.py rows, v3_eval/collect.py over stored transcripts), so the readers live
#       here, verbatim, and the product package carries no v3 code.
# Boundaries: PURE. Reads plain dicts, writes nothing, imports no kernel.
from __future__ import annotations

import json
import re

#: How much of a model's prose, or a call's arguments, one trace line keeps.
TEXT_MAX = 400
#: The edit verdict fields a trace keeps. Fingerprints are hashes, never geometry.
_EDIT_KEYS = ("op", "fingerprint", "defect_code", "status", "reason", "kept", "cleared",
              "remaining", "new")

_SECRET = re.compile(
    r"(sk-[A-Za-z0-9_\-]{12,}"                      # OpenAI / Anthropic style keys
    r"|(?i:bearer)\s+[A-Za-z0-9._\-]{8,}"           # bearer tokens
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*\.?[A-Za-z0-9_\-]*"  # JWTs
    r"|AKIA[0-9A-Z]{16}"                            # AWS access key ids
    r"|AIza[0-9A-Za-z_\-]{30,}"                     # Google API keys
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)")


def redact(text: object, limit: int = TEXT_MAX) -> str:
    """`text` clipped to `limit` characters with secret-shaped tokens replaced."""
    out = _SECRET.sub("[redacted]", "" if text is None else str(text))
    return out if len(out) <= limit else out[:limit] + f"...(+{len(out) - limit} chars)"


def _tool_result(message: dict) -> dict | None:
    """The envelope's `tool_result` when `message` carries one, else None."""
    content = message.get("content")
    if not isinstance(content, str) or "tool_result" not in content:
        return None
    try:
        body = json.loads(content)
    except (TypeError, ValueError):
        return None
    result = body.get("tool_result") if isinstance(body, dict) else None
    return result if isinstance(result, dict) else None


def _edit_verdict(result: dict) -> dict | None:
    if result.get("tool") != "edit" or not result.get("ok"):
        return None
    data = result.get("data") or {}
    if not isinstance(data, dict) or "status" not in data:
        return None  # a reset, or a shrunk envelope
    return {k: data[k] for k in _EDIT_KEYS if k in data}


def _edits(record: dict) -> list[dict]:
    return [v for m in record.get("messages") or () if isinstance(m, dict)
            for r in [_tool_result(m)] if r is not None
            for v in [_edit_verdict(r)] if v is not None]


#: The rollback bucket for edits that ran but whose result the conversation no longer shows.
ELIDED = "unknown (result elided)"


def _is_reset(args: object) -> bool:
    """True when an edit call's (clipped) argument text asked for a reset of the clone."""
    text = str(args or "")
    try:
        body = json.loads(text)
    except (TypeError, ValueError):
        return '"reset": true' in text
    return isinstance(body, dict) and body.get("reset") is True


def outcome(record: dict) -> dict:
    """One region's row: how it ended, what it spent, what its edits did, and WHY NO PACKAGE."""
    conclusion = record.get("conclusion") or {}
    form = str(conclusion.get("form") or "")
    end = str(record.get("end") or "")
    reason = str(conclusion.get("reason") or record.get("reason") or "")
    # THE CONVERSATION IS NOT THE LEDGER. Past CONVERSATION_BYTES_MAX the driver replaces old tool
    # results with `elided` stubs, so the visible edit verdicts undercount. `turns` (one per call,
    # never elided) says how many edits RAN; `edits` (the kept-edit log) says how many were kept;
    # the visible verdicts give the reasons they can, and the rest are counted as elided.
    edits = _edits(record)
    turns = record.get("turns")
    log = record.get("edits")
    ran = sum(1 for t in (turns if isinstance(turns, list) else ()) if isinstance(t, dict)
              and t.get("tool") == "edit" and t.get("ok") and not _is_reset(t.get("args")))
    tried = max(len(edits), ran)
    kept = max(sum(1 for e in edits if e.get("kept")), len(log) if isinstance(log, list) else 0)
    rolled: dict[str, int] = {}
    for e in edits:
        if not e.get("kept"):
            key = str(e.get("reason") or e.get("status") or "unknown")
            rolled[key] = rolled.get(key, 0) + 1
    unseen = tried - kept - sum(rolled.values())
    if unseen > 0:
        rolled[ELIDED] = unseen
    spent = record.get("spent") or {}
    why = ""
    if form != "package":
        parts = [end or "no ending"]
        if reason:
            parts.append(reason)
        if form and form != "package":
            parts.append(f"concluded {form}")
        if not tried:
            parts.append("no edit tried")
        elif not kept:
            parts.append("no edit kept (" + ", ".join(
                f"{k} x{n}" for k, n in sorted(rolled.items())) + ")")
        why = "; ".join(parts)
    return {"region": record.get("region"), "tier": record.get("tier", ""), "end": end,
            "form": form, "reason": redact(reason),
            "tool_calls": int(spent.get("tool_calls") or 0),
            "model_calls": int(spent.get("model_calls") or 0),
            "seconds": float(spent.get("seconds") or 0.0),
            "edits": {"tried": tried, "kept": kept,
                      "rolled_back": dict(sorted(rolled.items()))},
            "why_no_package": redact(why)}


# --- the review, for audit -------------------------------------------------------------------
#
# STORED, NEVER FED BACK. What a judged package's review said, as MEASURED fields only: the
# verdict, the tier that gave it, the session's fixed revert reason and the measured objection (a
# field name from a closed tuple plus the session's own value). The reviewer's prose
# (`review_reason`) is not copied: it is the reviewer's, and a report a customer or an author can
# read must not carry it. Nothing here reaches an author's attempt log.

#: The measured blocks of `package_review.evidence_of` that may travel into a row, each named so
#: nothing arrives by being copied through. Scalars and small dicts of numbers or code names.
_EVIDENCE_MEASURED = (
    "area_mm2", "volume_mm3", "faces", "solids", "diagonal_mm", "area_mm2_before",
    "volume_mm3_before", "deviation_status", "deviation_basis", "deviation_mm",
    "deviation_samples", "deviation_faces", "deviation_faces_skipped", "removed",
    "mesh_before", "mesh_after",
    # WHICH ARTEFACT `mesh_after` IS, and the other reading when they disagree. The reviewer
    # judges the DELIVERED STEP, because a repaired shape can fail in memory and mesh once
    # exported (measured on abc 0060_00608290, three probes each way). A row that carried only
    # the authoritative number would hide exactly the disagreement these keys exist to show.
    "mesh_after_source", "mesh_after_in_memory",
    "defects_cleared", "defects_revealed", "defects_remaining",
)
#: Evidence keys that are PROSE and never travel: the author's own words for what it meant to do,
#: and the words of this region's earlier review rejects.
_EVIDENCE_PROSE = ("author_claim",)


def measured_evidence(evidence: object) -> dict:
    """The MEASURED half of the evidence a review verdict was made on. PROSE-FREE, BY NAMING.

    WHY A ROW NEEDS IT. Two gate runs at one commit judged the same operation on the same target
    and reached opposite verdicts - one reject naming `mesh_after` as still failing, one accept -
    and neither could be explained, because the row kept the verdict and dropped what it was made
    on. Without this, "the reviewer is inconsistent" and "the probe gave a different answer" look
    identical in the data, and they are very different problems.

    BUILT BY NAMING EVERY KEY, like `evidence_of` itself: an operation's own evidence dict, a raw
    reply, or any field a future caller leaves in the block cannot reach a row by default. The
    operation list keeps WHAT ran and how it ended, never why; an earlier reject is a COUNT, never
    its words. A clipped block is reported as clipped rather than as an empty measurement.
    """
    if not isinstance(evidence, dict) or not evidence:
        return {}
    if "clipped" in evidence and len(evidence) == 1:
        return {"clipped": str(evidence["clipped"])}
    out: dict = {key: evidence[key] for key in _EVIDENCE_MEASURED if key in evidence}
    if isinstance(evidence.get("ops"), list):
        out["ops"] = [{"op": str(op.get("op", "")), "status": str(op.get("status", ""))}
                      for op in evidence["ops"] if isinstance(op, dict)]
    rejects = evidence.get("review_rejects")
    if isinstance(rejects, dict):
        out["review_rejects"] = {"count": int(rejects.get("count") or 0)}
    for prose in _EVIDENCE_PROSE:
        out.pop(prose, None)
    return out


def review_of(package: dict) -> dict:
    """One judged package's review, prose-free: the verdict, and the measurements it was made on."""
    objection = package.get("review_objection")
    row = {"region": package.get("region_index"), "status": str(package.get("status") or ""),
           "reason": str(package.get("reason") or ""),
           "reviewed": str(package.get("reviewed") or ""),
           "review_tier": str(package.get("review_tier") or ""),
           "objection": dict(objection) if isinstance(objection, dict) else None}
    measured = measured_evidence(package.get("review_evidence"))
    return {**row, "evidence": measured} if measured else row
