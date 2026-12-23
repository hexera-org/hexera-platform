# Responsibility: A conversation from before the plan's record (application/plan_record), with the analysis Opus set on the
# user's latest message (purpose_map.ANALYSIS_SET), as such a session is stored.
from __future__ import annotations

from meshpipeline.application import purpose_map as pm


def said_route(messages, analysis: str = "fea") -> list:
    out = [dict(m) if isinstance(m, dict) else m for m in messages]
    for m in reversed(out):
        if isinstance(m, dict) and m.get("role") == "user":
            m[pm.ANALYSIS_SET] = analysis
            break
    return out


__all__ = ["said_route"]
