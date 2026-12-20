# Responsibility: Name every RETIRED setting (settings/inventory.REMOVED) a process was started with, so a stale value
#   is never silently ignored.
# Boundaries: names and guidance only, never a value. The API refuses to start on one (runtime/startup.validate);
#   the Celery workers, the mesh job and the maintenance sweep log each one as a warning and carry on.
# Collaborates with: settings/inventory.retired_present, runtime/startup.py, runtime/celery_worker.py,
#   runtime/mesh_runner.py, runtime/maintenance_sweep.py.
from __future__ import annotations

import logging
import os

from meshpipeline.settings import inventory

logger = logging.getLogger(__name__)


def present() -> list[tuple[str, str]]:
    """(name, why it was removed) for each retired setting this process has a value for (a blank one is skipped)."""
    return inventory.retired_present(os.environ)


def warn(process: str) -> list[str]:
    """Log each retired setting this process has a value for, as a warning; the names found."""
    found = present()
    for name, reason in found:
        logger.warning("%s: %s was removed and is ignored here (remove it from this environment): %s",
                       process, name, reason)
    return [name for name, _ in found]


__all__ = ["present", "warn"]
