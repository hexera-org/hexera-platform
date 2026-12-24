# Responsibility: Mark the distribution's root package and state the version it reports; and have every program of ours calculate
#                 alike, whatever processor it runs on.
# Boundaries: the version string and that one setting only - importing the package pulls in no submodule.
import os

__version__ = "0.1"
__all__ = ["__version__"]


def _one_arithmetic(flags: str = "/proc/cpuinfo") -> None:
    """THE SAME PART GETS THE SAME MESH ON EVERY MACHINE: numpy's and scipy's OpenBLAS picks its code by the processor, and the last
    digits differ from one to the next. That was enough to lay 223 elements on a thin part where another machine laid 177 (23 Dec).
    One code for all that have its instructions (AVX2: every machine we run on); a machine without them keeps its own choice, for
    a code it cannot run ends the program. Read when numpy is loaded, so it is set here, before any module of ours loads it, and
    handed on to every child program."""
    try:
        with open(flags) as fh:
            has = next((line for line in fh if line.startswith("flags")), "").split()
    except OSError:
        return
    if "avx2" in has and "fma" in has:
        os.environ.setdefault("OPENBLAS_CORETYPE", "Haswell")          # (one set from outside stays)


_one_arithmetic()
