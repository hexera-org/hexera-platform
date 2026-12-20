"""Normalise recorded cases where `app record` got a wildcard wrong (whole-app rule 4 allows narrowing a
wildcard and normalising noise in a case; it never changes what a case expects of real behaviour).

Run after every `rust-anything app record`: python3 -I rust/tools/narrow_cases.py rust/app-cases/http

- A minted API key's `key_prefix` and `presented` differ in the same characters between two runs, so one
  `[..]` swallows the end of `key_prefix` and the whole `presented` field. Each gets its own wildcard.
- A presigned URL's SigV4 credential carries the signing day (`...%2F20261220%2F...`), the same in both
  recording runs, so it is recorded literally and would fail on any other day: it becomes `[..]`.
"""
import pathlib
import re
import sys

folder = pathlib.Path(sys.argv[1])
changed = 0
for body in folder.glob("*.body"):
    try:
        original = body.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        continue  # a binary body (a picture) holds nothing to narrow
    text = original
    if text.endswith('"key_prefix":"hx_live_[..]"}') and '"presented"' not in text:
        text = text[:-1] + ',"presented":"hx_live_[..]"}'
    text = re.sub(r"(X-Amz-Credential=[^&\"]*?%2F)\d{8}(%2F)", r"\1[..]\2", text)
    if text != original:
        body.write_text(text, encoding="utf-8")
        changed += 1
print(f"normalised {changed} case(s)")
