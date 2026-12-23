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
Status: superseded by ADR-008 (2026-12-19)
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
Every heavy step runs through `rust/capped.sh` (4 cores, 6 GB, nice 15), one at a time. Added after a
first gate run overlapped the unit tests and the machine's load reached 60 on 32 cores.

## ADR-008: Autonomous porting
Status: accepted (2026-12-19), supersedes ADR-006
Context: The owner asked for the service-layer port to run without stopping for go-ahead, checked
against the Python original with rust-anything's tools.
Decision: Port unit after unit without waiting between units or waves. Every unit still has to pass
`diff` and `gate`, and the front door still has to replay 100%. Checks that only an owner may loosen
(`--accept-*` flags, `known-diffs.jsonl`, `known-failures.txt`, tolerances, `[[size]]` decisions,
obligation waivers, attestations and bindings) are never used on the agent's own initiative: such a
unit is parked, listed under "Owner decisions waiting" in MAP.md, and the port moves on.
Model-calling code is recorded against canned provider responses, not live calls, so recordings are
repeatable; live calls with the keys in `.env` are used only to check a finished unit's wiring.
Consequences: MAP.md and HANDOFF.md are kept current at each finished unit instead of at checkpoints.

## ADR-009: Bridging files that only inherit a package's block
Status: accepted (2026-12-19)
Context: `analyze` marks the whole `src/meshpipeline/` unit blocked because `fastapi` has no Rust
equivalent, and `bridge` refuses every file inside it, including files that import nothing from
FastAPI (e.g. `artifact_keys.py`, which imports nothing at all). Per ADR-008 the owner asked the
port to run without stopping.
Decision: `bridge --force` is used only for a file whose own imports do not include the blocking
dependency, checked before each use and noted in MAP.md. It is never used on a file that imports
the blocker. No other `--force` or `--accept-*` flag is covered by this.
Consequences: The forced unit still has to pass `diff` and `gate` unloosened before it is wired.

## ADR-011: Recordings run with the rate limits raised
Status: accepted (2026-12-20)
Context: A recording sends a few hundred requests a minute as one caller, so with the default limits
(240 per caller per minute) 300 of 582 cases recorded the limiter's 429 instead of the route's own
behaviour, hiding exactly the routes still to port.
Decision: The recording stack loads `rust/tools/record.env` (limits of a million per minute) for the
Python API, and the front door is replayed with the same file exported. The limiter itself is proven
separately, against Python, by a dedicated check rather than by masked route cases.
Consequences: Replay no longer exercises the 429 path; the limiter needs its own comparison check
(listed in MAP.md until it exists).


## ADR-012: Cutting the service/geometry tangle
Status: accepted (2026-12-20). The owner left it to the original intent: ADR-001 (accepted) already decides that
the geometry core stays Python behind one defined interface, and this is that interface. Deploying the geometry
service is still a human's step (AGENTS.md: agents deploy only to a personal slug, and none is assigned).
Context: ADR-001 keeps the geometry core (engines/, cad/) in Python behind "one defined interface" and says the
tangle must be cut along that boundary. 108 service-layer files (api, application, agents, engineer,
contracts, pipeline) import engines or cad today, in process. The imports are of two kinds: pure policy over
data (engines.registry 86 importers, purposes 23, capability 21, determinism 13, preflight 13, bucket_files 11,
quality_criteria 8, fitness 8; none imports numpy, OCP, gmsh or VTK) and real geometry (cad.* readers,
fea_measure, gmsh, the face maps, OCP on the upload path).
Decision:
1. Pure policy moves to Rust, unit by unit through rust-anything where the shapes allow, with the engine
   specs generated from the Python packages as tables (as rust/tools/gen_engine_tables.py does today). The
   Python geometry workers keep their own copies until they too are cut; a check compares the two.
2. Geometry the request path needs synchronously (face picks, the upload's unit evidence, the stage's views
   computed from stored arrays) is served by a Python geometry service: the existing worker image run as an
   internal HTTP service exposing a fixed, versioned set of functions with JSON in and out, reached only from
   the Rust backend. Long geometry work stays on the queue (Celery today, ADR-004's Redis queues later).
3. Each function crossing the seam gets a contract file (inputs, outputs, errors) and a recorded
   comparison against the in-process call it replaces.
Consequences: the lift needs the geometry service deployed beside the Rust binary (a new Cloud Run service,
an infra change for the owner to approve); until then, routes that need it stay proxied to Python. Policy
modules ported to Rust shrink what the seam must carry.

## ADR-013: Python 3.12 is the reference
Status: accepted (2026-12-20, owner: "This is fine" to moving production to 3.12).
Context: production runs CPython 3.11.17 (Dockerfile PYTHON_VERSION); the repo venv, and so every recording and
gate, runs 3.12.14. The two differ in float sum(), Unicode tables and some error texts.
Decision: 3.12 stays the reference. Production moves to 3.12 in its own change (the Dockerfile's
PYTHON_VERSION and its python-build-standalone release), proven by a dev deploy before it merges.
Consequences: no re-recording. The Dockerfile change is a follow-up for a human to deploy.

## ADR-014: No size allowances
Status: accepted (2026-12-20). The owner left the parked units to the original intent, which was that the
agent never loosens a check itself (an earlier self-written allowance was rejected).
Decision: no [[size]] entry is written. A unit over its size limit is made smaller (shared helpers folded, the
unit cut along its own seams) or kept in Python, and stays listed in MAP.md until one of those happens.

## ADR-015: Rust becomes the backend; `rust/` is only the workbench
Status: accepted (2026-12-21, owner: "its not contained in rust as its actually supposed to replace the actual backend",
and "make sure the replacements are faithful to the original python implementation").
Decision: `rust/` exists only while the original and the port are compared side by side. At cut-over (`app lift`) the Rust
code moves to the repository's main backend location, and what it replaces goes with the workbench: the Python modules,
the PyO3 bindings, the recordings and the front door's proxy. A Python module goes only when its port's gate passes on the
original as it then is, its exhaustive check agrees, and a reviewer who did not write it has looked for differences.
Consequences: nothing may be built that needs `rust/` to stay. Geometry that stays Python (ADR-012) is a service the
Rust backend calls, never the backend itself. Any change on main to a ported module is recorded and compared again.

## ADR-016: A size allowance for `src/meshpipeline/application/held_payload.py`
Status: accepted (2026-12-22, owner: "Allow held-payload-rs"). Amends ADR-014 for this one unit only.
Context: held_payload.py is 54 lines because Python's standard library does its work: `json.loads` on bytes (encoding
detection, UTF-8/16/32 with surrogatepass, the C scanner's exact error texts) and `json.dumps(ensure_ascii=False,
allow_nan=False, separators=(",", ":"))` with its UTF-8 encode. No crate and no gated port reproduces those exactly, so
the port (rust/held-payload-rs) rebuilds them: 607 lines, over the 3x + 50 limit. It matches Python on 593/593 recorded
cases and 91 held-out ones, every line reached.
Decision: `[[size]]` for this unit, up to 11x (rust/obligations-decisions.toml). Every other unit stays under ADR-014.
Consequences: a later shared, gated port of stdlib json would let this crate shrink back under the limit and the
allowance be removed.

## ADR-017: A dependency's sentence holds its words
Status: accepted (2026-12-23, owner: "sure if you think it helps"). Changes rust-anything's `literals` check (local patch
94249b6), which amends nothing else.
Context: the check fails a port whose code, or a gated dependency's, writes values its recording holds. card-rules-rs
records realistic card forms, so words such as "standard" and "tetrahedra" are recorded values, and the check found them
inside long prompt sentences of turn-rs, sentences turn.py spells word for word.
Decision: a recorded value found only inside a gated dependency's long literal (60 characters or more) that the
dependency's own original spells whole is ported with that sentence: excused, and counted on the verdict. A long literal
the original does not spell whole (a table the port encodes another way, such as `"a=b c=d"` or `"x|y|z"`) is judged as
before, and so is every literal of the port's own files. Two related local patches (0675d47, 01eda2b) leave out the
tool's own generated text in a dependency's bindings.
Consequences: card-rules-rs went from 9 flagged values to 7; those 7 sit in such tables and short table entries and need
a decision of their own.
