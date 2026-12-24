# What is left before the lift

The Python app serves 125 routes (enumerated through FastAPI's effective routers, as rust/tools/gen_python_routes.py
does). On 2026-12-23, 120 are wired to Rust units (MAP.md lists them; some still hand particular inputs to Python, as
each unit's row says). The 5 left are the settings-dependent pages; two wired routes still hand most of their work to Python:

- `POST /api/v1/simulation/{job_id}/dispute`: in Rust are the outcomes that change nothing (units/dispute_read.rs) and the
  send-back with words and no marks on a kept conversation whose part Opus owns (units/send_back.rs; check_dispute.sh).
  Python keeps marks (the face map), parts Opus does not own (the kept routes: face map, card put up,
  `change_reply.written`'s model call, the 409s after `_to_opus`), a colleague's session, and a card whose reading writes
  first (plan record settled, part check drawn again). The child job, operation key and enqueue are reached only from the
  card's Proceed;
- `POST /api/v1/chat/message`: the outcomes that change nothing, and a typed message (with or without a context) on Opus's
  part at the plan step with no run, are in Rust (units/chat_message.rs, units/opus_turn.rs; check_opus_message.sh). Python
  keeps faces and attachments; Opus's part before the plan step is in Rust when its bookkeeping writes nothing (units/opus_early.rs, check-hold-rs);
  Python keeps the check run again by itself and the naming queued once the route is set; runs going or dispatched; ended unasked turns; a card or plan record that must be
  written first; an internal flow on the record; every model call.
- (left) settings-dependent pages: `/api/docs`, `/api/redoc`, `/docs/oauth2-redirect`, `/openapi.json`, `/metrics`, which
  move at the lift.
- the card's Proceed: the plan card's run, the version card's save, the study card's first round and the family card's round on a part Opus owns are in Rust; the change card's start on Opus's part is in Rust too (units/press_change.rs); a kept route's change press, marks and odd card shapes stay Python's.

(`POST /api/v1/geometry/{session_id}/check/stop` is in Rust since 2026-12-23: the Celery remote-control broadcast is
rust/app/src/control.rs, reusable for other `control.broadcast` callers such as the cancel's revoke.)

The sections below are the older per-blocker notes (2026-12-21); where they list a route not in the list above, that
route has since moved to Rust or left main.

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

- (`PUT` and `GET /api/v1/organization/meshing-standard` are in Rust: the empty saves always; words when the model layer is
  installed, with no geometry service needed: the reading made on rust/model-inference (units/standard_reading.rs over
  notes-question-rs) and the page's lines (`MS.understood`) drawn by standard-lines-rs over notes-rules-rs, the reader's whole
  rules engine; check_standard.sh 0 differ, with and without a geometry service. With the model layer not installed, the
  geometry service reads and draws as before. Left: route-general `MS.lines` and `MS.merge` / `decide` (the run-time merge, for
  the routes), and readings nested over 400 deep or holding U+10F800..U+10FFFF.)
- `POST /api/v1/chat/message`, `GET /api/v1/chat/engineer/{session_id}/{key}`, `POST /api/v1/chat/engineer/{session_id}/stop`.

### The chat card and engineer state (`application/card_press`, `application/engineer_chat`, `application/chat_extras`)

- `GET /api/v1/chat/history/{session_id}`: it keeps owed and unasked replies (writes), decorates the stored
  messages with the workspace's extras, draws the live card (`card_press.current`), the brief and the restage.
- `GET /api/v1/chat/card/{session_id}`, `POST .../approve`, `POST .../repair`.
- `POST /api/v1/chat/notes`, `DELETE /api/v1/chat/notes/{session_id}/{note_id}`, `POST /api/v1/chat/attachments`.

### The geometry worker seam (ADR-001: the geometry core stays Python)

The API process itself reads CAD with OCP for some calls today. These need the one interface Rust calls the
Python geometry workers through (an open design item in HANDOFF.md).

- (upload finalize and step-file are in Rust through the geometry service when it is configured; assembly uploads with `parts`, and multipart shapes other than one file part, stay Python's)
- (both face picks, the stage's `.../check/faces/at` and a finished run's `/simulation/{job_id}/faces/at`, are in Rust
  through the geometry service (ADR-012) when `GEOMETRY_SERVICE_URL` is set, Python's otherwise)
- `POST /api/v1/geometry/{session_id}/check/model`, `.../check/model/read`, `.../check/parts`,
  `.../check/parts/finalize`, `.../check/retry`, `.../check/confirm` (writes that enqueue worker steps).

### Stored geometry data read with numpy (face maps, plan sizes)

Reads of stored facts only (API-NO-CAD), but through numpy: face maps loaded from stored arrays, `np.unique`
ordering, float sums. They need careful units of their own (application/face_pick, plan_sizes.merged, wall_map).

- (the Thickness and Sizes views are in Rust through the geometry service when it is configured; the Sizes view's
  check covers its no-plan and ownership answers only, as no seeded session holds a plan face by face; the "Your
  model" panel, `GET .../check/model`, is in Rust the same way: model_spec.view and the engineer's solid-path rule),
  `.../check/parts` (the intake agent's owed reply: step 3). `GET /api/v1/geometry/{session_id}/check` is in Rust
  through the service (get_check's body run there; its pure pieces are units still to port).

## Scale

What the remaining routes reach, in Python lines (2026-12-20): agents 32.7k, engineer 17.8k, application
54.8k (much of it already reached by ported routes), contracts 16.9k, adapters 9.5k. The service layer that
ADR-001 assigns to Rust is still mostly in Python behind these routes; the geometry core (engines 215k,
cad 143k) stays Python by ADR-001.

## Multi-unit chains (no single blocker, long)

- `POST /api/v1/simulation/{job_id}/cancel`: in Rust are the outcomes that change nothing (units/cancel_read.rs), the
  cancel of a job of no part, and the cancel of a job of a part whose follow-up and job_end hooks Rust does exactly
  (units/job_end.rs, cancel_followup.rs, cancel_restore.rs, cancel_measures.rs, cancel_workspace.rs): leftovers from the
  slots or a stored engineer record, answers and pictures, claims, the kept card with an older waiting card replaced and
  pushed, the chat line; viewer payloads, workspace records and check lists Python cannot read included. Python keeps a job
  of a part whose follow-up asks Opus (engineer_chat.ask / _ask_unasked: opus_turn.rs), whose new card would stop a waiting
  study or family (card_rule._retire -> study_lead.retire: stop_study, the study_ended hooks, pump); a viewer payload past
  the grid cap with no grid kept and no geometry service (grid_of's thinning: an exact port needs scipy's cKDTree tie
  order); a record archive that is not plain or that safe_extract_tar refuses, a build path climbing out with ..; a step log
  of a line past 200 brackets, or of 64+ steps with a time that is no finite number; the odd stored files and values listed
  in MAP.md; and a part id in another spelling.
  The whole cancel, for reference:
  - under the lock: lease eviction, the terminal transition, the review park, the final-result builders
    (`merge_durable_facts`, `build_cancelled_result`) and the terminal outbox;
  - after the commit: the Celery revoke, the outbox delivery, `engineer_followup.after_run` and the
    workspace's `job_end` hooks.
- The card's Proceed: the plan card's run, the version card's save, the study card's first round and the family card's round
  (first, or adding) and the change card's start on a part Opus owns are in Rust (units/press_start.rs, press_version.rs,
  press_study.rs, press_family.rs, press_change.rs). Python keeps a region swarm's first round, a study whose read reaps it,
  a kept route's change press (the change run, change_reply.written's model call, the child job), a change card with marks
  (face map) or of odd shapes, a plan whose part is not Opus's once armed,
  family payloads of odd shapes or that fail only after a write, and a launcher other than Celery.
- `POST /api/v1/simulation/{job_id}/dispute` (the outcomes that change nothing and the send-back with words on Opus's part
  are in Rust; marks, the kept routes' card and reply wait on the face map and the model layer). (`/review/run` is in Rust with review on and off: units/review_run.rs, the enqueue of the parked job; Python keeps a
  non-Celery launcher, unreadable stored JSON, a non-dict payload and a held-repair check the store failed.) `/review/decision` is in Rust with review on and off
  (units/review_decision.rs, the redirect's interpreter on rust/model-inference).

## Left for the lift itself

- `GET /readyz`: it describes the serving process, including its in-process circuit breakers, which the front
  door cannot see while Python serves behind it. After the lift Rust reports its own.
- `GET /health`, the docs, `/metrics` and the static UI. (Both WebSockets, `/api/v1/ws/{job_id}/stream` and
  `/api/v1/ws/chat/{session_id}/stream`, are in Rust: units/trace_policy.rs and units/chat_push_frame.rs.)
