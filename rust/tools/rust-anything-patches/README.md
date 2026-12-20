# Local fixes to rust-anything 6.3.0

Each patch fixes a bug a port exposed in rust-anything itself, kept apart from the port as the
tool's own process asks, with a test that fails without it and an independent review.

| Patch | Bug | Tests | Review | Used by |
| --- | --- | --- | --- | --- |
| `0001-gate-literals-python-implicit-concatenation.patch` | `gate`'s literals check did not join Python's implicit string concatenation (`"a " "b"`), so a faithful port of a message table failed as "the original spells out none of them" | `gate::tests::literals_read_python_implicit_concatenation_as_spelled_by_the_original` (fails without the fix), `gate::tests::python_concatenated_strings_decode_like_python` | fresh agent, 2026-12-19: no blocking issue; its findings (f-string braces before escapes, `t""` strings, CRLF, error nodes, line continuations, nested runs, hex digits) are all in the patch | `rust/errors-rs` |

Apply and build (capped):

    cp -r ~/.cargo/registry/src/*/rust-anything-6.3.0 /tmp/ra && cd /tmp/ra
    git init -q && git add -A && git commit -qm base && git am <this folder>/0001-*.patch
    <repo>/rust/capped.sh cargo build      # binary: target/debug/rust-anything

To send upstream: open a pull request at https://github.com/erkamyaman/rust-anything with the patch.
