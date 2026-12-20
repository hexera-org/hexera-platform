# What is left before the lift

The Python app serves 118 operations (its OpenAPI paths) plus `/health`, `/readyz`, the WebSockets and the
settings-dependent docs/metrics/static paths. On 2026-12-20, 66 of the 118 are answered in Rust (MAP.md lists
them by unit). This file lists the rest by what blocks each, so the next unit can be picked by its blocker.
Update it when a route moves.

## Blocked by a subsystem not yet in Rust

### The model layer (`adapters/model_inference`, `contracts/model_inference`, `contracts/decision_cache`; ~2.8k lines)

Async orchestration over providers: route choice, breakers, capacity admission, telemetry, the decision cache.
ADR-004 says providers are called over their HTTP APIs and ADR-008 that recordings use canned provider
responses. Port it as glue-level Rust with a fake provider server (as check_stripe.sh fakes Stripe), not as
recorded units.

- `PUT /api/v1/organization/meshing-standard`: words that need reading call the builder model
  (`MS.read_at_save`). The answer for read words also needs `MS.understood` (engines/meshing_standard,
  engines/mesh_requirements) and `key_of` (a hash over the full prompt and tool schema). Only the empty-text
  cases could be answered without it.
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

## Blocked by an owner decision (size; MAP.md "Owner decisions waiting")

- `GET /api/v1/parts/{sid}/builds/{n}/outputs`, `/histogram`, `/spreads`, `/surface`, `/grid-surface`,
  `/compare/{name}.png`, `GET /api/v1/parts/{sid}/fields`, `POST /api/v1/parts/{sid}/series` (build-ledger-data-rs).
- `GET /api/v1/simulation/{job_id}/repair/report.html` (repair-report-rs).

## Multi-unit chains (no single blocker, long)

- `POST /api/v1/simulation/{job_id}/cancel`:
  - under the lock: lease eviction, the terminal transition, the review park, the final-result builders
    (`merge_durable_facts`, `build_cancelled_result`) and the terminal outbox;
  - after the commit: the Celery revoke, the outbox delivery, `engineer_followup.after_run` and the
    workspace's `job_end` hooks.
- `POST /api/v1/simulation/{job_id}/dispute`, `GET /api/v1/simulation/{job_id}/review`,
  `POST /api/v1/simulation/{job_id}/review/decision`.
- `POST /api/v1/account/erasure`.

## In progress

- The Stripe family (a helper, 2026-12-20): `POST /api/v1/billing/checkout`, `/billing/credits/checkout`,
  `/billing/plan`, `/billing/portal`, `POST /api/v1/webhooks/stripe`, `GET`/`POST
  /api/v1/admin/billing/organizations/{organization_id}/invoices`, `POST /api/v1/admin/billing/meter/sweep`.

## Left for the lift itself

- `GET /readyz`: it describes the serving process, including its in-process circuit breakers, which the front
  door cannot see while Python serves behind it. After the lift Rust reports its own.
- `POST /auth/session`: Firebase token verification (Google's certificates) and account provisioning. Only
  the refusals can be recorded locally; the accepted path needs canned certificates and keys.
- `GET /health`, the WebSockets (`/api/v1/ws/{job_id}/stream`, `/api/v1/ws/chat/{session_id}/stream`; the
  tickets are in Rust and the sockets are spliced to Python today), the docs, `/metrics` and the static UI.
