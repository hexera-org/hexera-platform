# Responsibility: Translate an engineer's free-text redirect into a catalogue directive, or honestly refuse.
# Owns: the interpreter prompt, the Interpretation result and its playback string.
# Boundaries: it NEVER executes; the directive is judged by the review session. Total: never raises.
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from meshpipeline.agents.repair_review import _wire
from meshpipeline.contracts.repair_redirect import (
    honest,
    interpreter_system,
    interpreter_user,
    judged,
    refusal,
)
from meshpipeline.settings import cad_repair as rcfg

logger = logging.getLogger(__name__)

NO_MODEL = ("review is running without a model, so i cannot read free-text redirects right "
            "now; pick one of the listed operations instead")

INTERPRETER_SYSTEM = interpreter_system(_wire.CATALOGUE_TEXT)


@dataclass(frozen=True)
class Interpretation:
    kind: str                       # "directive" | "refusal"
    playback: str = ""              # what the engineer confirms
    op: str = ""
    scope: str = ""                 # "item" | "group"
    targets: list = field(default_factory=list)
    defect_code: str = ""
    defect_fingerprint: str = ""
    item_id: str = ""
    source: str = "engineer"
    reason: str = ""

    @property
    def directive(self) -> dict:
        """The Task-4 wire dict."""
        return {"op": self.op, "targets": list(self.targets), "defect_code": self.defect_code,
                "defect_fingerprint": self.defect_fingerprint, "source": self.source,
                "item_id": self.item_id}


def _refusal(reason: str) -> Interpretation:
    return Interpretation(**refusal(reason))


def _honest(reason: object) -> str:
    return honest(reason, _wire.CATALOGUE_LIMITS)


async def interpret(text: str, item: dict, group: list[dict], *, job_id: str,
                    stopped_because: str = "") -> Interpretation:
    try:
        return await _interpret(text, item, group, job_id, stopped_because)
    except Exception as exc:  # noqa: BLE001 - total
        logger.warning("repair review interpreter failed: %s", type(exc).__name__)
        return _refusal(_honest("i could not read that redirect"))


async def _interpret(text: str, item: dict, group: list[dict], job_id: str,
                     stopped_because: str) -> Interpretation:
    if not _wire.configured():
        return _refusal(NO_MODEL)
    user = interpreter_user(text, item, group, stopped_because)
    reply = await _wire.ask(INTERPRETER_SYSTEM, user, job_id=job_id,
                            timeout_s=float(rcfg.CAD_REPAIR_REVIEW_LLM_TIMEOUT_S))
    return Interpretation(**judged(reply, item, group, _wire.CATALOGUE, _wire.CATALOGUE_LIMITS))
