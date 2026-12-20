# Rust port: map

**Goal:** the hexera-platform backend service layer as a Rust app, with the Python original kept
as reference and the geometry core (`cad/`, `engines/`) kept as Python workers
([ADR-001](DECISIONS.md#adr-001-rust-owns-the-service-layer-the-geometry-core-stays-python-workers)).

New sessions: read this file, then `HANDOFF.md` when it exists, then load the `rust-anything`
skill (`whole-app.md`).

## Decisions

| ADR | Topic |
| --- | --- |
| [001](DECISIONS.md#adr-001-rust-owns-the-service-layer-the-geometry-core-stays-python-workers) | Rust service layer, Python geometry workers |
| [002](DECISIONS.md#adr-002-equivalence-bar) | Equivalence bar |
| [003](DECISIONS.md#adr-003-compatibility-surface-stays-fixed-during-the-port) | Compatibility surface fixed |
| [004](DECISIONS.md#adr-004-rust-stack) | Rust stack |
| [005](DECISIONS.md#adr-005-cutover-beside-the-original) | Cutover beside the original |
| [006](DECISIONS.md#adr-006-checkpoints) | Checkpoints |
| [007](DECISIONS.md#adr-007-working-constraints) | Working constraints |
| [008](DECISIONS.md#adr-008-autonomous-porting) | Autonomous porting (supersedes 006) |

## Phases

| # | Phase | State |
| --- | --- | --- |
| 1 | Decisions (round 1) | done 2026-12-19 |
| 2 | Map the service/geometry boundary | done 2026-12-19 (findings in HANDOFF.md) |
| 3 | Research dependencies into `research/` | open |
| 4 | Record the app (`app record --http`) | open (needs a running stack) |
| 5 | Front door (`app front-door`), replay 100% | open |
| 6 | Port units wave by wave | in progress (leaf files first) |
| 7 | Lift, prove, cut over | open |

## Units

Units are single files bridged on their own (`bridge <file>`), leaves of the service layer first.
The analysis sees `src/meshpipeline` as one tangled unit, so file units need `--force` (ADR-009).

| Unit | Crate | State | Notes |
| --- | --- | --- | --- |
| `artifact_keys.py` | `rust/artifact-keys-rs` | **done**: gate passed (4688/4688 recorded, 673 fresh + 1050 perturbed held-out) | `held_keys` kept in Python (unbounded on huge ints); port it with `application/privacy_service._erase_bytes` |
| `errors.py` | `rust/errors-rs` | **parked**: diff 390/390 with messages compared, held-out 22 + 50 match, cargo test/fmt/clippy pass; gate fails only `literals` | Literal check false positive: Python writes the messages as adjacent literals it joins at compile time, and the check does not join them on the Python side. Waiting for a rust-anything fix (see "Tool issues"). `FailureClass`, `SystemFailure`, `classify_exception`, `classify_api_failure`, `is_database_busy`, `record_dead_letter` kept in Python |
| `contracts/element_words.py` | `rust/element-words-rs` | **done**: gate passed (296 recorded, 65 held-out) | Pattern translated to Python `re` semantics: IGNORECASE classes (`i`~`ı`/`İ`, `s`~`ſ`, `k`~Kelvin), Python `\w`/`\b` |
| `contracts/mesh_purpose.py` | `rust/mesh-purpose-rs` | **done**: gate passed (36 recorded) | |
| `contracts/review_outcome.py` | `rust/review-outcome-rs` | **done**: gate passed (227 recorded, 64 held-out) | `ReviewVerdict`, `ReviewExecution` enums kept in Python |
| `contracts/display_names.py` | `rust/display-names-rs` | **done**: gate passed (565 recorded, 165 held-out) | |
| `contracts/true_size.py` | `rust/true-size-rs` | **done**: gate passed (91 recorded, 41 held-out) | `SizeVerdict`, `judge` kept in Python (return a dataclass). `float()` of non-ASCII digit strings not ported (ASCII only) |
| `contracts/body_names.py` | `rust/body-names-rs` | **parked**: 1444/1444 recorded, 331 held-out match; clippy, tests pass; gate fails only `size` | Uses the shared `rust/py-compat` crate (Python str/repr, truthiness, iteration, `re` semantics), whose 449 lines the gate counts against each small unit. Waiting on the owner decision below |
| `contracts/api_key.py` | `rust/api-key-rs` | **done**: gate passed (515 recorded, 164 held-out) | `hash_secret`, `secret_matches` (constant-time, Python's non-ASCII `TypeError`); `mint` (random) and `parse` (returns a dataclass) kept in Python |

Next leaves to take: the remaining pure `contracts/` files (`engine_text`,
`one_click`, `shell_thickness`, `geometry_units`: needs py-compat, waits on decision 1), then `redis_keys.py` with `settings`.
Shared Python-semantics helpers (whitespace, IGNORECASE classes, mapping markers) repeat per crate
for now; fold them into one crate at the lift.

## Tool issues (rust-anything 6.3.0)

- `gate` literals check: does not join Python implicit string concatenation (`"a " "b"`), so a port that returns those messages fails as "the original spells out none of them". Blocks `errors-rs`.
- PyO3 bindings: arity error says "takes 1 positional arguments" where Python says "argument" (only seen with a wrongly passed keyword-only argument).

## Owner decisions waiting

1. **Shared helper crate and the size check.** `rust/py-compat` holds Python built-in semantics every unit needs.
   The gate's `size` check counts a path dependency's lines as part of each unit (3x the Python + 50), so a small
   unit that uses it fails (`body_names`: 217 port lines + 449 shared, limit 227). Options: a standing `[[size]]`
   allowance for `py-compat` (recommended), or copy only the needed helpers into each unit.

## Open questions

- Personal dev slug for this task (ADR-005).

## Out of scope

- Frontend: `apps/`, `ui/`, `packages/`.
- Geometry core `cad/`, `engines/` (ADR-001), until a later ADR.
- Security audit (after the port, ADR-007).
