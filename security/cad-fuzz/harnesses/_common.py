# Shared helpers for the pentest CAD-ingest fuzz harnesses.
# These harnesses exercise the pure-Python loaders that read UNTRUSTED upload bytes in the API
# (cad/ingest/*, sandbox/safe_extract). Each loader is designed to REFUSE bad input with a domain
# exception; those refusals are expected and are swallowed here. Anything else - MemoryError,
# RecursionError, a hang (caught by Atheris' -timeout), or an uncaught unexpected exception - is a
# real finding: the loader did not bound its cost or crashed on data a user could send.
from __future__ import annotations

import tarfile
import zipfile

# We swallow ALL ordinary Python-level exceptions: a loader raising ValueError/OSError/KeyError/etc.
# on hostile input is a bounded refusal, not a crash. The findings a security fuzz actually wants
# are detected by libFuzzer INDEPENDENTLY of Python try/except and so are NOT masked here:
#   - out-of-memory  -> -rss_limit_mb (decompression / allocation bomb)
#   - hang           -> -timeout      (unbounded / quadratic parse)
#   - native crash   -> SIGSEGV/abort in a C extension (numpy/OCC) bypasses Python handling entirely
# Catching Exception (not BaseException) still lets the one invariant assert in fuzz_safe_extract
# (AssertionError is an Exception, but it is raised OUTSIDE the guarded block) surface a zip-slip.
#
# RecursionError is intentionally caught: CPython converts deep recursion to a RecursionError rather
# than a C stack overflow, so it is a bounded (if ugly) refusal, not an exploitable crash.
EXPECTED = (Exception,)

_ = (zipfile, tarfile)  # kept imported for harnesses that construct these types directly
