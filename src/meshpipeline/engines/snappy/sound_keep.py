# Responsibility: Keep a run's sound OpenFOAM mesh aside while a later run of the same attempt tries again, and put it back when that later run comes out broken or builds nothing (LAD-cfd-3).
# Boundaries: files only - which mesh is sound is the caller's call (agents/builder/tools/meshing._never_lose_a_valid_mesh).
# Collaborates with: agents/builder/tools/meshing.py.
from __future__ import annotations

import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

#: where the sound mesh waits
SOUND_KEEP = ".sound_pass_mesh"
#: what a run's mesh is, on disk: the mesh, its measurement beside it and the volume export the review slices
SOUND_ITEMS = ("constant/polyMesh", "mesh_quality.json", "VTK")


def _remove(p: Path) -> None:
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)


def sound_kept(workspace: Path) -> bool:
    """Whether an earlier run's sound mesh is kept aside (keep_sound_mesh)."""
    return (Path(workspace) / SOUND_KEEP / "0" / "owner").exists()


def keep_sound_mesh(workspace: Path) -> bool:
    """Copy the case's mesh aside (SOUND_ITEMS), replacing an older one. Never raises; False when nothing is kept."""
    ws = Path(workspace)
    dst = ws / SOUND_KEEP
    try:
        if not (ws / "constant" / "polyMesh" / "owner").exists():
            return sound_kept(ws)
        _remove(dst)
        dst.mkdir()
        for k, rel in enumerate(SOUND_ITEMS):
            src = ws / rel
            if src.is_dir():
                shutil.copytree(src, dst / str(k))
            elif src.exists():
                shutil.copy2(src, dst / str(k))
        return True
    except OSError:
        logger.warning("the sound mesh could not be kept aside", exc_info=True)
        _remove(dst)
        return False


def restore_sound_mesh(workspace: Path) -> bool:
    """Put the kept sound mesh back as the case's mesh (and drop the later run's measurement and export with it).
    False when none was kept."""
    ws = Path(workspace)
    kept = ws / SOUND_KEEP
    if not (kept / "0" / "owner").exists():
        return False
    try:
        for k, rel in enumerate(SOUND_ITEMS):
            _remove(ws / rel)
            if (kept / str(k)).exists():
                (kept / str(k)).rename(ws / rel)
        return True
    except OSError:
        logger.warning("the kept sound mesh could not be put back", exc_info=True)
        return False
