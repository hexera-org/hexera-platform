# Shared helpers for the pentest CAD-ingest fuzz harnesses.
# These harnesses exercise the pure-Python loaders that read UNTRUSTED upload bytes in the API
# (cad/ingest/*, sandbox/safe_extract). Each loader is designed to REFUSE bad input with a domain
# exception; those refusals are expected and are swallowed here. Anything else - MemoryError,
# RecursionError, a hang (caught by Atheris' -timeout), or an uncaught unexpected exception - is a
# real finding: the loader did not bound its cost or crashed on data a user could send.
from __future__ import annotations

import tarfile
import zipfile

# Exceptions the loaders raise ON PURPOSE for malformed/oversized/hostile input. Swallow these.
EXPECTED = (
    ValueError,          # covers ReadLimitExceeded, EcxmlError, SurfaceError, WorkspaceExtractionError
    OSError,
    UnicodeError,
    zipfile.BadZipFile,
    tarfile.TarError,
    EOFError,
)

# Deliberately NOT swallowed (treated as findings if raised): RecursionError, MemoryError,
# SystemError, KeyError, IndexError, AttributeError, TypeError - these signal a parser bug rather
# than a bounded refusal.
