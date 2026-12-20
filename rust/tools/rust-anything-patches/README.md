# Local fixes to rust-anything 6.3.0

Each patch fixes a bug a port exposed in rust-anything itself, kept apart from the port as the
tool's own process asks, with a test that fails without it and an independent review.

| Patch | Bug | Tests | Review | Used by |
| --- | --- | --- | --- | --- |
| `0001-gate-literals-*.patch` | `gate`'s literals check did not join Python's implicit string concatenation (`"a " "b"`), so a faithful port of a message table failed as "the original spells out none of them" | `gate::tests::literals_read_python_implicit_concatenation_as_spelled_by_the_original` (fails without the fix), `gate::tests::python_concatenated_strings_decode_like_python` | fresh agent, 2026-12-19: no blocking issue; its findings (f-string braces before escapes, `t""` strings, CRLF, error nodes, line continuations, nested runs, hex digits) are all in the patch | `rust/errors-rs` |

| `0002-*`, `0003-*` | the generated Python package exported PyO3 functions directly, so a wrong call to a function with keyword-only parameters said "missing 1 required keyword argument" where CPython says "keyword-only argument"; with error-message comparison on, every such case failed | `codegen_py::tests::keyword_only_functions_get_the_originals_signature_in_python`; the generated wrapper was run under CPython against the original on 16 call patterns, all word for word | fresh agent, 2026-12-20: blocking finding (drivers pass renamed keyword names) fixed in 0003 by skipping the wrapper for renamed parameters; raw identifiers fixed; colliding names refused | `rust/projects-rs` |
| `0004-*`, `0005-*` | rustfmt on the patched files | `cargo fmt --check` | | || `0006-*` | the generated front-door router imported every route method function, e.g. `patch` for a route chained as `.patch(...)`: an unused import that fails clippy `-D warnings` (and `app lift`) | `front_door_http::tests::units_route_with_kill_switches_and_fallback` (new assertion fails without the fix) | fresh agent, 2026-12-20: nothing blocks | `rust/app` |

| `0007-*` | `bridge` kept a function that writes a module global (`global x`) but bridged the functions that read it; their ports read a copy nothing installs (`version_service.probed_plan` reads the count probe `celery.py` installs) | `lang::python::tests::reads_of_a_global_another_function_rebinds_block_the_bridge` (fails without the fix; with 0010 also class methods, keyword names, parameters, read-only `global`) | fresh agent, 2026-12-20: nothing blocks; should-fix findings (class methods not covered, a read-only `global` counted as a rebind) fixed in 0010; left as known gaps: reads through a helper function, default arguments and decorators, names bound only in a nested lambda or comprehension (blocked conservatively) | `rust/version-service-rs` |
| `0008-*`, `0009-*` | the generated router chained `get(..).fallback(original::proxy)` per path; axum's method fallback adds `Allow: GET,HEAD` to the original's answer for a method no unit takes | `front_door_http::tests::units_route_with_kill_switches_and_fallback` (new assertions fail without the fix); the generated router compiled and replayed 681/681 in `rust/app` | fresh agent, 2026-12-20: nothing blocks; HEAD in a lifted app now maps to its GET route (0010), in the front door it goes to the original | `rust/app` |

Apply and build (capped):

    cp -r ~/.cargo/registry/src/*/rust-anything-6.3.0 /tmp/ra && cd /tmp/ra
    git init -q && git add -A && git commit -qm base && git am <this folder>/000*.patch
    <repo>/rust/capped.sh cargo build      # binary: target/debug/rust-anything

To send upstream: open a pull request at https://github.com/erkamyaman/rust-anything with the patch.
