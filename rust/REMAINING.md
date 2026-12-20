# What is left before the lift

The Python app serves 118 operations (its OpenAPI paths) plus `/health`, `/readyz`, the WebSockets and the
settings-dependent docs/metrics/static paths. On 2026-12-20, 76 of the 118 are answered in Rust (MAP.md lists
them by unit). This file lists the rest by what blocks each, so the next unit can be picked by its blocker.
Update it when a route moves.

## Blocked by a subsystem not yet in Rust

### The model layer (`adapters/model_inference`, `contracts/model_inference`, `contracts/decision_cache`; ~2.8k lines)

Async orchestration over providers: route choice, breakers, capacity admission, telemetry, the decision cache.
ADR-004 says providers are called over their HTTP APIs and ADR-008 that recordings use canned provider
responses. Port it as glue-level Rust with a fake provider server (as check_stripe.sh fakes Stripe), not as
recorded units.

Done (2026-12-20): steps 1-5 below are `rust/model-inference`, a standalone crate; rust/tools/check_models.sh runs 64
fake-provider scenarios (openai, deepinfra, deepseek, anthropic: retries, Retry-After, timeouts, streams, tool calls,
breakers, capacity, failover) and 34 configuration checks through Python and Rust and finds them the same. Step 6, the
decision cache, is `decision_cache.rs` (CachingModelRouter, `_route_model`, records in the object store under
`decision-cache/v1/`, byte-compatible keys and records): check_models.sh adds 17 scenarios (profiles `decisions`,
`decisions_nostore`, `decisions_cross`, the last replaying what the other side wrote) and 5 configuration checks. Left:
the crate's wiring into rust/app, and the agents over it. Not ported, by design: the SDKs'
platform headers (they name the Python client), Langfuse tracing (acts only with its keys set), the engineer's
`live_reply` stream watcher.

Plan (2026-12-20):
- Build it as its own library crate, `rust/model-inference`, so it compiles and tests on its own before
  the front door depends on it. Bottom-up:
  1. the route types (`contracts/model_routing.py`: Capability, FailureCategory, the failover sets,
     QuotaDomain, RouteTarget, RetryPolicy, ModelRoute);
  2. the routes (`adapters/model_inference/routes.py`, from the agents' settings modules);
  3. the providers over HTTP (`providers.py`, `anthropic_api`/`openai_api`, `messages.py`, `streaming.py`);
  4. the attempt loop (`routing.py`: backoff with jitter, Retry-After, capacity admission, breakers,
     usage, RouteExhausted text);
  5. the router and its role calls (`router.py`, `contracts/model_inference.py`: call_builder_model and
     the rest);
  6. the decision cache (`contracts/decision_cache.py`).
- The route types and `RetryPolicy.backoff_for` are pure: bridge them with rust-anything where their
  shapes allow it.
- The rest is async I/O: check it with a fake provider server (as rust/tools/check_stripe.sh fakes
  Stripe), comparing the requests and the results Python and Rust produce for the same canned answers,
  failures and timeouts included.
- It unlocks no route by itself. Each consumer below is an agent (agents/intake ~ the chat's intake,
  agents/builder, agents/reviewer, the engineer) that has to be ported over it; ADR-004 says the langgraph
  agents become plain Rust state machines.

- `PUT /api/v1/organization/meshing-standard`: words that need reading call the builder model
  (`MS.read_at_save`). The answer for read words also needs `MS.understood` (engines/meshing_standard,
  engines/mesh_requirements) and `key_of` (a hash over the full prompt and tool schema). Only the empty-text
  cases could be answered without it; those are in Rust (clearing, Triangles with no words).
- `GET /api/v1/organization/meshing-standard` for a standard that was read: proxied today (needs `MS.understood`).
- `POST /api/v1/chat/message`, `GET /api/v1/chat/engineer/{session_id}/{key}`, `POST /api/v1/chat/engineer/{session_id}/stop`.
- `POST /api/v1/simulation/{job_id}/review/run`.

### The chat card and engineer state (`application/card_press`, `application/engineer_chat`, `application/chat_extras`)

- `GET /api/v1/chat/history/{session_id}`: it keeps owed and unasked replies (writes), decorates the stored
  messages with the workspace's extras, draws the live card (`card_press.current`), the brief and the restage.
- `GET /api/v1/chat/card/{session_id}`, `POST .../approve`, `POST .../repair`.
- `POST /api/v1/chat/notes`, `DELETE /api/v1/chat/notes/{session_id}/{note_id}`, `POST /api/v1/chat/attachments`.

### The geometry worker seam (ADR-001: the geometry core stays Python)

The API process itself reads CAD with OCP for some calls today. These need the one interface Rust calls the
Python geometry workers through (an open design item in HANDOFF.md).

- `POST /api/v1/upload/direct/{upload_id}/finalize`, `POST /api/v1/upload/step-file`.
- `POST /api/v1/geometry/{session_id}/check/faces/at`, `POST /api/v1/simulation/{job_id}/faces/at` (face pick).
- `POST /api/v1/geometry/{session_id}/check/model`, `.../check/model/read`, `.../check/parts`,
  `.../check/parts/finalize`, `.../check/retry`, `.../check/confirm` (writes that enqueue worker steps).

### Stored geometry data read with numpy (face maps, plan sizes)

Reads of stored facts only (API-NO-CAD), but through numpy: face maps loaded from stored arrays, `np.unique`
ordering, float sums. They need careful units of their own (application/face_pick, plan_sizes.merged, wall_map).

- `GET /api/v1/geometry/{session_id}/check/thickness`, `.../check/plan-sizes`, `.../check/shell-surface`,
  `.../check/model`, `.../check/parts`, `GET /api/v1/geometry/{session_id}/check` (the stage's main read).

## Scale

What the remaining routes reach, in Python lines (2026-12-20): agents 32.7k, engineer 17.8k, application
54.8k (much of it already reached by ported routes), contracts 16.9k, adapters 9.5k. The service layer that
ADR-001 assigns to Rust is still mostly in Python behind these routes; the geometry core (engines 215k,
cad 143k) stays Python by ADR-001.

## Blocked by an owner decision (size; MAP.md "Owner decisions waiting")

- `GET /api/v1/parts/{sid}/builds/{n}/outputs`, `/histogram`, `/spreads`, `/surface`, `/grid-surface`,
  `/compare/{name}.png`, `GET /api/v1/parts/{sid}/fields`, `POST /api/v1/parts/{sid}/series` (build-ledger-data-rs).
- `GET /api/v1/simulation/{job_id}/repair/report.html` (repair-report-rs).

## Multi-unit chains (no single blocker, long)

- `POST /api/v1/simulation/{job_id}/cancel` (its outcomes that change nothing are in Rust: `units/cancel_read.rs`; a job still going is cancelled by Python):
  - under the lock: lease eviction, the terminal transition, the review park, the final-result builders
    (`merge_durable_facts`, `build_cancelled_result`) and the terminal outbox;
  - after the commit: the Celery revoke, the outbox delivery, `engineer_followup.after_run` and the
    workspace's `job_end` hooks.
- `POST /api/v1/simulation/{job_id}/dispute`, `POST /api/v1/simulation/{job_id}/review/decision` (its redirect
  asks the model interpreter; with review off, its 409 is in Rust, as is `/review/run`'s).

## Left for the lift itself

- `GET /readyz`: it describes the serving process, including its in-process circuit breakers, which the front
  door cannot see while Python serves behind it. After the lift Rust reports its own.
- `POST /auth/session`: Firebase token verification (Google's certificates) and account provisioning. Only
  the refusals can be recorded locally; the accepted path needs canned certificates and keys. Plan:
  - verification (adapters/firebase_token/identity_platform.py over google.auth.jwt.decode, .venv) must accept
    exactly what Python accepts: alg RS256 or ES256 only; `kid` picks the cert, no `kid` tries every cert;
    RS256 over `header.payload`; `iat` and `exp` required and checked against the clock with no skew; `aud`
    equal to the project id (a list aud is refused); then `iss`, a subject (`user_id` or `sub`) and an email;
    the certs cached an hour. Every refusal is the same 401 (REFUSAL), so only the accept set must match;
  - an optional certs URL setting (default Google's) lets a check serve its own certificate and sign its own
    tokens, then compare accept/reject on both sides over many forged and valid tokens (expired, early, wrong
    kid, wrong alg, `none`, wrong aud/iss, list aud, missing claims, a signature from another key);
  - account_service.resolve_or_provision (307 lines: the uid path, linking, LinkRefused, SignupDisabled, the
    signup grant) as SQL in one transaction, compared as rows like check_erasure.sh; the audit lines after the
    commit.
- `GET /health`, the WebSockets (`/api/v1/ws/{job_id}/stream`, `/api/v1/ws/chat/{session_id}/stream`; the
  tickets are in Rust and the sockets are spliced to Python today), the docs, `/metrics` and the static UI.
