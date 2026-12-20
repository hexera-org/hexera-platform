# Responsibility: Pin RUN-4's "a pass our side never ran is ours" in the user's sentence: a mesh whose machine could not be started (a refused permission, a quota) or whose result never came back is never told as the part's geometry.
# Boundaries: the user's sentence for that outcome only (contracts/failure_cause.describe); the FEA rules ladder that read it is gone (R1, 20 Dec).
from __future__ import annotations

from meshpipeline.contracts.failure_cause import describe
from meshpipeline.contracts.mesh_execution import RUN_NOT_STARTED_TAG

# THE DEFECT (job bf863215, 26 Oct): every pass of an 11-part assembly came back "[CLOUD_RUN_FAILED] gmsh:
# HTTPError: 403 Client Error: Forbidden" and the user was told two faces of the CAD lay on top of each other.
FORBIDDEN_TAIL = (f"{RUN_NOT_STARTED_TAG} gmsh: HTTPError: 403 Client Error: Forbidden for url: "
                  "https://run.googleapis.com/v2/projects/p/locations/r/jobs/dev-mesh")


def test_the_user_is_told_it_is_ours_never_the_cads():
    what, nxt = describe("run_infrastructure", {"not_run": {"pass": 1, "where": "gce", "error": FORBIDDEN_TAIL}})
    assert "larger machine" in what and "refused permission" in what and "never ran" in what
    assert "our failure" in what and "CAD" not in what + nxt and "thicken" not in what + nxt
    what, _ = describe("run_infrastructure", {"not_run": {"pass": 2, "where": "cloud_run",
                                                          "error": "[CLOUD_RUN_FAILED] gmsh: ConnectionError"}})
    assert "service that runs the mesher" in what and "permission" not in what
