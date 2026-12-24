# Responsibility: WHAT OPUS'S OWN SCRIPT MADE, SEEN (Areen, 22 Dec: a refused script comes back with a picture): the part and the
#   script's own mesh from the same side, and that mesh close up where it is wrong, or at the spot it was written for.
# Owns: those shots. Boundaries: it draws; it judges nothing, and a script that had meshed nothing has none.
# Collaborates with: engineer/pictures.py (the drawing), engineer/session.py (shown with the script's answer).
from __future__ import annotations

from typing import Any

import numpy as np

from meshpipeline.engineer.spot_pictures import _Surface, reaches


def shots(scene: Any, surface: tuple[np.ndarray, np.ndarray] | None, at: list[list[float]], spot: dict[str, Any]) -> tuple[list[bytes], list[dict[str, Any]]]:
    """(the pictures, what each shows). `at`: the places the check named; with none, the stop's own."""
    from meshpipeline.engineer import pictures as PIC
    from meshpipeline.engineer.scene import view_basis
    if surface is None or not len(surface[1]):
        return [], []
    X, T = (np.asarray(v) for v in surface)
    box = np.asarray(scene.box, dtype=float)
    mid = (box[:3] + box[3:]) / 2
    place = np.asarray((at or spot.get("at_mm") or [X[T].mean(axis=(0, 1))])[0], dtype=float)
    way = place - mid
    way = way / (np.linalg.norm(way) or 1.0) + np.array([0.35, -0.35, 0.3]) * 0.5
    eye = mid + way / (np.linalg.norm(way) or 1.0) * float(scene.diag) * 2.0
    basis = view_basis({"eye": eye.tolist(), "target": mid.tolist(), "up": [0, 0, 1]}, scene.box)
    basis["source"] = "the whole part from the side of the place"
    made = _Surface(X, T)
    part, part_said = PIC.render(scene, basis, highlight=[f for f in spot.get("faces") or [] if str(f).startswith("F")])
    whole, whole_said = PIC.render(scene, basis, mesh=made, label=[])
    near, near_said = PIC.closeup(scene, made, place.tolist(), radius_mm=reaches(X, T, place, 0.0, float(scene.diag))[0])
    return [part, whole, near], [{**part_said, "shows": "the part"}, {**whole_said, "shows": "what the script made, from the same side"},
                                 {**near_said, "shows": "what the script made, close up" + (" where the check says" if at else " at the spot")}]
