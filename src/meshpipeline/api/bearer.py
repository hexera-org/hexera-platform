# Responsibility: Read the presented API key out of an Authorization header, by shape alone.
# Boundaries: strings only; whether the key is valid is api_key_service's judgement, who it names security.py's.
from __future__ import annotations

from meshpipeline.contracts import api_key

__all__ = ["_bearer_credential", "parsed_key"]

_BEARER_SCHEME = "bearer"


def _bearer_credential(authorization: str | None) -> str:
    scheme, _, value = (authorization or "").strip().partition(" ")
    return value.strip() if scheme.lower() == _BEARER_SCHEME else ""


def parsed_key(presented: str | None) -> list[str] | None:
    """`api_key.parse` as plain data: [key_prefix, secret], or None for a credential that is not one of ours."""
    parsed = api_key.parse(presented)
    return None if parsed is None else [parsed.key_prefix, parsed.secret]
