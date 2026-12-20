# Handoff

Read [MAP.md](MAP.md) first, then this, then load the `rust-anything` skill (`whole-app.md`).
Decisions: [DECISIONS.md](DECISIONS.md) (ADR-008: autonomous, no go-ahead stops; ADR-007: one heavy
step at a time through `rust/capped.sh`).

## Where the port stands (2026-12-19)

- Branch `rust-port`. Commits as `Raymond-dev-546730 <201197031+Raymond-dev-546730@users.noreply.github.com>`,
  no co-author trailer.
- Dev env: `.venv` (Python 3.12 via `uv`, runtime + dev requirements). `rust/capped.sh` puts it on PATH.
- Dead-code pass: 7 unreachable modules and 46 unreferenced plan docs removed (staged, commit pending
  on `make test-fast`). Reachability: `python3 -I rust/tools/reach.py . <roots>`, re-runnable from the production roots
  (`runtime.api_server`, `runtime.celery_worker`, `runtime.mesh_runner`, `runtime.migrate`,
  `runtime.worker_liveness`, `runtime.maintenance_sweep`, `runtime.meter_sweep`, `runtime.run_job`).
- First unit `artifact_keys.py`: ported, diff 4688/4688 exact. Gate was interrupted by a session
  restart; rerun it with `rust/capped.sh rust-anything gate rust/artifact-keys-rs`.
- Front door and `app record` not started. Recording the HTTP app needs Postgres, Redis and object
  storage; no personal dev slug has been given (ADR-005), so record locally first.

## Boundary facts that shape the next units

- Service code calls geometry almost entirely in-process (837 import lines in 125 service files,
  mostly lazy imports inside functions). The only real process seam today is the mesh exchange
  (tar in object storage + env vars + `result.json`, `contracts/mesh_execution.py`).
- Celery tasks (`adapters/pipeline_execution/celery.py`) run application code that imports geometry
  directly; under ADR-001 those tasks become the Python geometry workers the Rust side enqueues.
- Geometry imports service code back (contracts 543 lines, settings 117, sandbox 70). `contracts/`
  and `settings/` therefore stay importable from Python even after their Rust ports exist.
- Several `engines/` modules are pure policy (registry, purposes, capability, determinism,
  preflight, resolution_policy, bucket_files, dispatch): candidates to move to the Rust side.
- The API process itself runs OCP for one call (`api/v1/upload.py:487` -> `cad.unit_evidence`).

## Known pre-existing failures on main (not caused by the port)

- `make lint`: 21 ruff errors in 13 files (`tests/ui/*`, two `src` files).
- `make typecheck` with the full venv: 3 new errors (`runtime/shell_ai_entry.py`,
  `render/user_look.py`, `render/surface_extras.py`).
