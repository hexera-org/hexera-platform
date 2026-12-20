# Rust port: decisions

Architecture decision records for porting the hexera-platform backend to Rust. Numbered in order,
never renumbered. A changed decision gets a new ADR that supersedes the old one. Plan and claims
live in [MAP.md](MAP.md); domain terms in [GLOSSARY.md](GLOSSARY.md).

Facts behind these ADRs come from `rust-anything analyze . --lang python --whole-app --include 'src/**'`
(rust-anything 6.3.0, run 2026-12-19): one package `src/meshpipeline`, about 420k source lines,
every subpackage imports every other (one tangled unit), two FastAPI servers (`api/app.py`,
`runtime/mesh_runner.py`) and about 58 CLI entry points, most of them CAD and meshing children.

## ADR-001: Rust owns the service layer; the geometry core stays Python workers
Status: accepted (2026-12-19)
Context: `engines/` (217k lines) and `cad/` (143k lines) are about two thirds of the backend and are
built on C++ libraries reached through Python bindings: OpenCascade via OCP (128 files), gmsh (38),
VTK and pyvista (54), Netgen. gmsh has a C API a Rust crate can bind; OpenCascade and VTK have no
usable Rust bindings. The rest (API, application, agents, adapters, persistence, pipeline,
runtime, contracts, settings and smaller packages, about 150k lines) maps onto mature crates.
Decision: Port the service layer to Rust. The geometry core stays Python and runs as worker
processes that the Rust backend calls through one defined interface. The service/geometry split
is also the reorganization of the repository. Geometry units may move to Rust later where
bindings exist, gmsh first, each by its own ADR.
Consequences: The CRS rules in AGENTS.md keep applying unchanged to the Python repair code. The
tangled unit must be cut along this boundary before units can be bridged. The backend ships two
runtimes (a Rust binary, a Python geometry worker image) until a later ADR says otherwise.

## ADR-002: Equivalence bar
Status: accepted (2026-12-19)
Context: The console reads API responses, including error messages.
Decision: The Rust service answers the same routes with the same status codes and the same JSON
bodies. JSON object key order is not compared. Error messages and error bodies match byte for
byte (`--error-bodies exact`, the default).
Consequences: `app record` runs with `--http` and exact error bodies; recordings may normalize
key order only.

## ADR-003: Compatibility surface stays fixed during the port
Status: accepted (2026-12-19)
Context: The console and the Python geometry workers must keep working unchanged while units move.
Decision: Keep the Postgres schema, with the existing Alembic migrations in charge of it; the
environment variables and settings; the Redis key layout (`redis_keys.py`); the object-storage
layout (`artifact_keys.py`); and the event formats.
Consequences: sqlx queries target the Alembic-managed schema and do not run their own
migrations. Any change to one of these surfaces needs its own ADR.

## ADR-004: Rust stack
Status: accepted (2026-12-19)
Context: Dependency fits from the analysis: fastapi none, pydantic partial (serde, garde),
sqlalchemy/psycopg partial (sqlx), httpx/requests good (reqwest), redis good, celery partial,
langgraph unknown, anthropic/openai unknown.
Decision: tokio and axum for the servers; sqlx for Postgres; serde (plus garde where pydantic
validates) for the contracts; reqwest for outbound HTTP; the `redis` crate. Anthropic and OpenAI
are called directly over their HTTP APIs. The langgraph agents become plain Rust state machines.
Celery work moves to Redis-backed queues.
Consequences: Each dependency gets a `research/<topic>.md` from primary sources before the units
that use it are ported. pydantic validation error text must still meet ADR-002 where it reaches
the console.

## ADR-005: Cutover beside the original
Status: accepted (2026-12-19)
Context: AGENTS.md: agents deploy only to a personal dev slug; shared dev and production are
human-run.
Decision: The Rust API runs beside the Python one in a personal dev environment and sees a copy of
real traffic (`app shadow`) before it takes over. Shared dev switches only after merge, by a human.
Consequences: Needs a personal dev slug owned by this task (not yet given).

## ADR-006: Checkpoints
Status: accepted (2026-12-19)
Decision: Stop for the owner's go-ahead after each wave of units, reporting gate and replay
results, the fallback rate and what is next. Within a wave, continue without asking.
Consequences: `HANDOFF.md` and `MAP.md` are updated at every checkpoint.

## ADR-007: Working constraints
Status: accepted (2026-12-19)
Context: Other workloads run on the development machine.
Decision: Run heavy steps one at a time and at low priority (`nice`). Commits are authored as
`Raymond-dev-546730` with no co-author trailer, on the `rust-port` branch. The security audit with
codex-security runs after the port, not during it. The frontend (`apps/`, `ui/`, `packages/`) is
out of scope.
Consequences: No parallel subagent waves on this machine unless the owner relaxes this.
