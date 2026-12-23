# Responsibility: Tell a program's own words in its log from the warnings of the libraries it uses.
# Boundaries: text only. What is taken from the words that are left is each reader's own.
# Collaborates with: engineer/routes/base (the last words of a child, on every route), engines/bodyfit/runner,
# engines/netgen/runner, engines/checkmesh_validity.
from __future__ import annotations

import re

#: how Python writes a library's warning: "file:line: SomethingWarning: ...", then that line of its source, two spaces in
_WARNING = re.compile(r"^\S.*?:\d+: \w*Warning: ")


def own_words(text: str) -> str:
    """`text` without the warnings of libraries: they say nothing of what the program did or how it ended."""
    out, source = [], False
    for line in text.splitlines(keepends=True):
        if _WARNING.match(line):
            source = True
            continue
        if source and line.startswith("  ") and line.strip():
            source = False
            continue
        source = False
        out.append(line)
    return "".join(out)


__all__ = ["own_words"]
