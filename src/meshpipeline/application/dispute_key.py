# Responsibility: Name one dispute operation: the digest of who asks, which finished run, and what they said.
# Boundaries: pure; no database, store or clock. Moved unchanged out of application/dispute_operation, which imports it
# back (the claim and the dispatch stay there).
from __future__ import annotations

import hashlib
import json
import uuid


def operation_key(owner_id: str, parent_job_id: uuid.UUID | str, user_dispute: dict) -> str:
    # THE identity of one dispute operation: who is asking, which parent they are disputing, and
    # what they actually said. CANONICALISATION IS STATED, NOT INFERRED - the only normalisation is
    # the one the route has already applied when it built `user_dispute` (mode restricted to
    # rebuild/accept, comment truncated to 2000, each flag's patch to 128 and note to 500).
    # Nothing further is folded: whitespace, letter case and flag ORDER are all meaningful, because
    # the comment is stored and shown verbatim and a reordered flag list is a different set of
    # places to look. Two requests are one operation only when the intent that would be dispatched
    # is identical. The owner is inside the digest, so no two tenants can ever collide on a key.
    intent = {
        "owner":   owner_id,
        "parent":  str(parent_job_id),
        "mode":    user_dispute.get("mode", ""),
        "comment": user_dispute.get("comment", ""),
        "flags":   user_dispute.get("flags", []),
    }
    canonical = json.dumps(intent, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["operation_key"]
