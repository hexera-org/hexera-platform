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

## Phases

| # | Phase | State |
| --- | --- | --- |
| 1 | Decisions (round 1) | done 2026-12-19 |
| 2 | Map the service/geometry boundary | in progress |
| 3 | Research dependencies into `research/` | open |
| 4 | Record the app (`app record --http`) | open (needs a running stack) |
| 5 | Front door (`app front-door`), replay 100% | open |
| 6 | Port units wave by wave | open |
| 7 | Lift, prove, cut over | open |

## Units

Not yet cut. The analysis sees one tangled unit (all of `src/meshpipeline`); units are defined
once the boundary map (phase 2) is done.

## Open questions

- Personal dev slug for this task (ADR-005).
- Commit email (author name is fixed by ADR-007).

## Out of scope

- Frontend: `apps/`, `ui/`, `packages/`.
- Geometry core `cad/`, `engines/` (ADR-001), until a later ADR.
- Security audit (after the port, ADR-007).
