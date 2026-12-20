"""Narrow wildcards `app record` widened past one JSON field (whole-app rule 4 allows narrowing).

Run after every `rust-anything app record`: python3 -I rust/tools/narrow_cases.py rust/app-cases/http

- A minted API key's `key_prefix` and `presented` differ in the same characters between two runs,
  so one `[..]` swallows the end of `key_prefix` and the whole `presented` field. Each gets its own.
"""
import pathlib
import sys

folder = pathlib.Path(sys.argv[1])
fixed = 0
for body in folder.glob("*.body"):
    text = body.read_text(encoding="utf-8")
    if text.endswith('"key_prefix":"hx_live_[..]"}') and '"presented"' not in text:
        body.write_text(text[:-1] + ',"presented":"hx_live_[..]"}', encoding="utf-8")
        fixed += 1
print(f"narrowed {fixed} case(s)")
