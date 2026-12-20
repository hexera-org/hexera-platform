# Responsibility: Declare the geometry check's switches - how long the picture-naming step may take and
# whether the part is looked at for the chat (every upload is scouted: there is no switch for that).
# Boundaries: settings only; read by the worker task (run). Nothing here decides what the check says.
from __future__ import annotations

from meshpipeline.settings.env import bool_env, optional_env

#: Seconds the vision naming step may spend before the check ships with the code's own names.
#: The pictures are few and the answer is short; a minute is generous.
GEOMETRY_CHECK_VISION_TIMEOUT_S: int = int(optional_env("GEOMETRY_CHECK_VISION_TIMEOUT_S", "60"))

#: CHAT-llm9: whether the scout, once its record is stored, has the naming step's vision model look at a few of its
#: pictures and store a short understanding of the part for the chat (application/part_seen). One call per new file
#: per owner; the same bytes again reuse it.
PART_UNDERSTANDING_ENABLED: bool = bool_env("PART_UNDERSTANDING_ENABLED", "true")
#: Seconds that look may take; past it there is no understanding and the chat works from the numbers.
PART_UNDERSTANDING_TIMEOUT_S: int = int(optional_env("PART_UNDERSTANDING_TIMEOUT_S", "60"))
