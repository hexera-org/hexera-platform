#!/usr/bin/env bash
# The text rules rust/consent-rs rests on, against CPython 3.12 over every code point: what `str.casefold()` leaves
# for `[^0-9a-z]+` (consent._raw_words on the character alone), `_sre.unicode_tolower`, `_sre.unicode_iscased`, and
# whether `[0-9a-z]` matches it under re.IGNORECASE. Exit 0 when every one agrees.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CASES=${CHECK_TMP:-${TMPDIR:-/tmp}}/consent-text-cases.json
"$ROOT/.venv/bin/python" -I - "$CASES" <<'PY'
import json, re, sys, _sre
sys.path.insert(0, "src")
from meshpipeline.agents.intake import consent
rows = []
for cp in range(0x110000):
    if 0xD800 <= cp < 0xE000:
        continue
    c = chr(cp)
    rows.append([cp, " ".join(consent._raw_words(c)), _sre.unicode_tolower(cp), bool(_sre.unicode_iscased(cp)),
                 re.match(r"[0-9a-z]", c, re.IGNORECASE) is not None])
json.dump(rows, open(sys.argv[1], "w"))
print(len(rows), "code points written")
PY
cd "$ROOT/rust/consent-rs"
CONSENT_TEXT_CASES="$CASES" cargo test --quiet every_casefold_and_ignorecase_rule_is_cpythons -- --ignored --nocapture 2>&1 \
  | grep -E 'test result|panicked|differ|compared'
