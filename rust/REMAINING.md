# What is left before the lift

Audited route by route on 2026-12-23 (after 18bb86ac2). FastAPI declares 123 method-routes (2 WebSockets) plus
`/static`, `/metrics`, `/openapi.json`, `/api/docs`, `/api/redoc` and `/docs/oauth2-redirect`. units/mod.rs wires 118 of
the 123 to Rust. Legend: GS = Rust only when `GEOMETRY_SERVICE_URL` is set, else Python (rust/app/src/geometry.rs);
ML = Rust only when the model layer is installed (rust/app/src/models.rs). MAP.md's rows list each unit's hand-overs.

API-key callers (`Authorization: Bearer <api key>`): resolved in Rust (auth.rs, bearer-rs) and served by most units
(check_api_keys.sh: mix, gated, limits and edges profiles SAME), every unit gated with `auth::left_to_python` (tenant
scope's 403s, the cancel, approve and change, reading stop, confirm check, review decision/run, the job socket through
`auth::compare_raises`). No unit hands key callers to Python for being key callers (2026-12-25: `auth::needs_python` removed): chat/message,
the dispute, chat history, the engineer poll and studies decide with `left_to_python`, read the caller before counting
only through `auth::peek`, and on every hand-over after resolving give back the transport count and the key's plan
window (`resolve_counted` + `give_back`). check_api_keys.sh (edges, limits, gated) covers them, and check_opus_message.sh,
check_dispute.sh, check_chat_history.sh and check_study_engine.sh send a KEYED share (default 0.3) of key callers,
comparing the rate-limit counts. Keys still reach Python only through `auth::plan_needs_python` (upload, the card's
press: a key naming a plan) and `left_to_python` (a USER_TOKEN_SECRET that is not UTF-8).

Never answered by Rust: none (2026-12-24).

Rust only under GS: `POST /api/v1/chat/attachments` (without GEOMETRY_SERVICE_URL Rust answers only the refusals made
before any read: form 422, 404, 409, 30-file 422, empty, sizes, kind; files to read, other form shapes and Unicode 15.0
names are Python's), `GET .../check`, plan-sizes, thickness, `builds/{n}/grid-surface`,
`upload/direct/{id}/finalize`, `upload/step-file` (single file part; assembly `parts` stays Python), `POST .../check/retry`
(decided in Rust; the writes and the check served through the service: retry_scout, restart_naming, stage_check),
the part check's bookkeeping and Opus's reopen (chat message before the plan step, history, engineer poll).

Partly in Rust (the main cases still handed to Python):
- `PUT`/`GET /api/v1/organization/meshing-standard`: words under ML, else GS, else Python.
- `POST .../review/decision`: under ML for one item's answer; `apply_all` in Rust without ML (Python only for a sample
  size Python's int() alone reads, or stored JSON not read here). `POST .../review/run`: Rust bar a non-Celery launcher,
  odd stored JSON, or a payload queue.rs's saferepr would misrepresent. `POST /api/v1/admin/repair/jobs/{id}/standalone`:
  Rust in every posture; live mode hands Python a non-Celery launcher, an id or body only Python parses (pydantic
  conversions, NaN, an integer -0), and a stored payload that is truthy but not a dict, deep, or holding a store marker.
- `GET .../studies/{id}` and `/graph`, `POST .../stop`: Rust, including the lead's wake, a hook's read that reaps again,
  and a family end with no version to write (units/study_wake.rs, family_end.rs). Python keeps a family end that writes a
  member's version or meets an unsynced job of the part, a wake whose chat records or turn only Python reads, odd
  woken/pending/worker/pool shapes, and a non-Celery launcher.
- `POST /api/v1/chat/message`: attachments only where units/chat_message_files.rs leaves them (an index only json.loads
  reads, an entry public raises on, a read text with a NUL or a code point from U+10F800 up, a store failure other than
  a missing object while reading a text, ids holding half of a surrogate pair; otherwise attachments, with or without
  faces, are in Rust on every Opus path); parts Opus does not own, except a typed message while its run goes, or with no
  run while the file's unit holds the part check (STAGE_UNIT), while the check is drawn (STAGE_CHECKING when the words
  are owed an answer, the wait line alone when not), or when the hold says "failed" (the check-failed line, or a step
  run again under GS) or "queue" (the naming queued under GS, with a typed answer to the purpose question said back by
  the intake model, CFDREQ-37), each with the note owed when the unit is left to the stage (units/message_runs/
  intake_turn.rs, intake_settle.rs; Python's when the note would carry the model spec or part views, the card sync after
  the turn beside a study of the part's, replacing a waiting study/family/version/change card, changing within 90 s, or
  over a brief only Python builds, a reading of the notes waits for the sizing, the check would move on within 90 s, the
  user carried on past a failed check, or a hold write has no geometry service; the plan step's turns stay Python's);
  the part check's bookkeeping without a geometry service (under GS it is in Rust: units/check_bookkeeping.rs); a card
  or plan record that writes first.
- `GET /api/v1/chat/history/{s}` and `GET /api/v1/chat/engineer/{s}/{key}`: the history on a part no Opus path owns only for
  a reply to keep, a card sync beside a study or one card_kept.rs leaves to Python, and a brief only Python builds (the
  older routes' history is otherwise in Rust: units/chat_history.rs `kept_part`); the engineer poll on parts Opus does not
  own; `_route_set`'s apply where its keep writes the conversation or dimensionality (a hand-over, a 2D case taken back);
  without a geometry service also the `_part_again` reopen and a route set whose bookkeeping queues the naming or reruns
  the check (under GS both are in Rust: units/check_bookkeeping.rs). There is no GET /api/v1/chat/brief (FastAPI declares
  none); `_brief` is reached through the history and the plan-step turns (`_requirement_reply`, `_question_reply`), which
  stay Python's on a kept part. shell-plan-count-rs leaves a shell count with requirements or a target typed to Python
  (`shell_side`, the worker).
- `GET /api/v1/chat/card/{s}`, `/repair`, `/save`: the older routes' sync putting a plan's card up where it would
  replace a waiting study, family, version or change card, or beside any study, or whose brief carries a whole thermal
  model's job sheet (`thermal_wording.job_sheet`, not ported) or JSON only Python reads or half a surrogate pair (the
  put-up itself and build_brief are in Rust: units/card_kept.rs, plan_brief.rs); a take-back beside any study; a draw
  with no geometry service; a Save of `part.*` rows; an older card whose record cancel_restore.rs leaves to Python.
  (Settle, restage and served_for_opus through the service `stage_of`/`draw`, the withdraw, the writes on parts no Opus
  path owns, and an older card taking its plan's commands are in Rust: units/card_stage.rs, card_kept.rs,
  card_commands.rs.)
- `POST .../card/approve` and `/change`: on a part no Opus path owns, cards other than a change card and a press whose
  older-route sync writes first; a kept change card with marks, on a failed run, on another conversation's run or an Opus
  run on a kept conversation, a `_rerun_base` that reads a scale, odd intake fields or payload markers (the rest of a kept
  change card's start is in Rust: units/press_kept.rs). Also a study whose read reaps a worker, a plan that leaves Opus
  once armed, a non-Celery launcher, odd payloads, change-card marks on a Mid_ patch or a map Rust does not read.
- `POST .../check/confirm`: parts Opus does not own, bodies holding a lone surrogate / NaN / an int past 64 bits, a form
  re-read in the unit that pydantic converts, a check not named yet off an FEA part with no geometry service (with one:
  the service's `served_proposal`), user openings with no geometry service. (The body's validation, its 422s and
  conversions, the interpretation-refusal 500, ECXML ensure_fixed_unit, the FEA surface/shell settle and the handler's
  AttributeError 500s are in Rust: validation.rs, confirm_check.rs, confirm_shell.rs. Opus's flow-part edits go through
  the service `user_openings` in Rust.)
- `GET .../check/parts`: a reply owed that owed_reply.rs leaves to Python: a plan card plan_brief.rs leaves to Python
  (thermal job sheet, JSON only Python reads, surrogate halves; a stale card on an FEA made plan whose body names hold
  halves); a delivered study build whose view is remade on reading (or holds NaN, an infinity or a text past U+10F800); a
  look at the part's pictures whose view key is not text or whose owner's cache entry only Python reads; a stale card only
  Python reads; blank notes; odd face maps; any document only Python reads; and kept notes whose unread card would owe
  one. (In Rust: the count line after a chat note and the card's read, units/model_card.rs, parts_check.rs; the owed
  reply, units/owed_reply.rs, with a made plan's card (plan_brief.rs), faces picked, the look at the part's pictures
  (part_look.rs), a study build's view in look_up_mesh (study_look.rs) and the check's sizing (sizes_said.rs).)
- `POST /api/v1/simulation/{job_id}/cancel`: see "Multi-unit chains" below.
- `POST /api/v1/simulation/{job_id}/dispute`: marks on a Mid_ patch or a map Rust does not read; on a kept route, a run
  whose viewer holds a place index, a part with pictures (the vision look) or a model spec record (change_reply.rs); a
  failed run whose viewer payload only Python reads (two rows, bytes only its json.loads reads, no dict, past 32 MiB);
  marks on a run with no conversation that start nothing (kind cannot: the reply with no session); payloads whose
  intake_patches or user_notes list() refuses (Python's 500); a kept card that replaces another or stops a study; a card
  that writes first (the settle chain). (The child job starts only on the card's Proceed, card_press's route.)

Moving at the lift: `/`, `/ui`, `/ui/{path}`, `/static/*`, `/readyz`, `/metrics`, `/openapi.json`, `/api/docs`,
`/api/redoc`, `/docs/oauth2-redirect`. (`/health` and both WebSockets are in Rust.)

The sections below are the older per-blocker notes (2026-12-21), kept for their detail; the list above is current.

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

### The chat card and engineer state (`application/card_press`, `application/engineer_chat`, `application/chat_extras`)

- `GET /api/v1/chat/history/{session_id}`: it keeps owed and unasked replies (writes), decorates the stored
  messages with the workspace's extras, draws the live card (`card_press.current`), the brief and the restage.
- `GET /api/v1/chat/card/{session_id}`, `POST .../approve`, `POST .../repair`.

### The geometry worker seam (ADR-001: the geometry core stays Python)

The API process itself reads CAD with OCP for some calls today. These need the one interface Rust calls the
Python geometry workers through (an open design item in HANDOFF.md).

- (upload finalize and step-file are in Rust through the geometry service when it is configured; assembly uploads with `parts`, and multipart shapes other than one file part, stay Python's)
- (both face picks, the stage's `.../check/faces/at` and a finished run's `/simulation/{job_id}/faces/at`, are in Rust
  (face-map-read, face-hits-rs, pinned to OpenBLAS Haswell); the service, or Python without one, only for Mid_ patches,
  maps Rust does not read and answers holding NaN, +-inf or -0)
- `POST .../check/retry` is in Rust under GEOMETRY_SERVICE_URL (units/check_retry.rs): decided in Rust, the writes and the
  check served by the service. `.../check/parts` and `.../check/confirm`: partly
  in Rust (see the list above).

### Stored geometry data read with numpy (face maps, plan sizes)

Reads of stored facts only (API-NO-CAD), but through numpy: face maps loaded from stored arrays, `np.unique`
ordering, float sums. They need careful units of their own (application/face_pick, plan_sizes.merged, wall_map).

Face maps are read and picked in Rust (face-map-read, face-reads-rs, face-hits-rs): verify, resolve_marks, face_at and
face_among, against a Python reference pinned to OpenBLAS Haswell. Left: Mid_ patches (they need the viewer payload's
place index read); plan_sizes and wall_map, still on the service; setting `OPENBLAS_CORETYPE=Haswell` in the Python
images, so Python's fallbacks agree with Rust on edge clicks (a deploy step for the owner).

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
  of a part Opus is asked about whose turn reads what only Python reads (a flow through the part on the plan's record:
  flow_set; an upload GeometrySourceRef refuses; records only json.loads reads) or whose owner cannot be read as data,
  whose new card would stop a waiting
  study whose family end writes a member's version or meets an unsynced job of the part; a viewer payload past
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
  press_study.rs, press_family.rs, press_change.rs). Python keeps a study whose read reaps a worker,
  a kept route's change press with marks or on a failed run (the rest is in Rust: units/press_kept.rs), a change card with marks
  on a Mid_ patch or of odd shapes, a plan whose part is not Opus's once armed,
  family payloads of odd shapes or that fail only after a write, and a launcher other than Celery.
- `POST /api/v1/simulation/{job_id}/dispute` (the outcomes that change nothing and the send-back with words on Opus's part
  are in Rust, and marks tied by a kept map or with none; a kept route's rebuild, with or without marks, and its failed runs are in Rust too: units/change_reply.rs,
  kept_change.rs). (`/review/run` is in Rust with review on and off: units/review_run.rs, the enqueue of the parked job; Python keeps a
  non-Celery launcher, unreadable stored JSON, a non-dict payload and a held-repair check the store failed.) `/review/decision` is in Rust with review on and off
  (units/review_decision.rs, the redirect's interpreter on rust/model-inference).

## Known Rust defects to fix (found 2026-12-24)

- Ports that write a float with `%g`/`format(x, "g")` (not `repr`) have not been audited against CPython at powers of
  two and ties; the repr writers were fixed 2026-12-24 (`py_compat::shortest_e`).
- `rust/py-compat/target/` is tracked build output; untrack and ignore it (and `rust/face-map-read/target/`) at the lift.
- queue.rs's result backend is one per process (Celery's is per thread): after a Redis restart Python lets each thread's
  first publish write once to the dead socket, Rust once overall; during a stall publishes queue instead of stalling in
  parallel. TLS alerts not mapped keep rustls' words.
- card_press approve/change on a plan card with `commands: null` is still Python's whole (card_press.rs `foresee`);
  card_commands.rs can carry it.
- Fold kept_change.rs's copies onto `card_view::{front, user_notes_of}` and cancel_followup's `card_row`, `put_up`,
  `replaced`, `emit_card`, `waiting_studies`, `keep` (now `pub(in crate::units)`; open the private module chain
  projects -> cancel_read -> job_cancel -> job_end -> followup).
- Dedupe `tenant_scope::view` and billing_stripe's organization_view read; tenant_scope's `trim()` should be py-strip.
- card_form `with_live` mutates the caller's form in Python (ids written into its limits/outputs/variables); the port
  does not. No case reaches a rendered difference; port it or prove it unreachable.
- Re-run check_api_keys gated with mix's study cases ahead of the account export, to confirm build_ledger_record's
  flush order (UPDATEs before INSERTs, as SQLAlchemy's save_obj).
- check_geometry_service.sh does not compare the service's `stage_of` and `draw` with the in-process call; they are
  covered end to end by check_card_view.sh and check_confirm.sh. (It compares `served_proposal`, 160 cases SAME.)
- Copies to fold (2026-12-25): plan-look-rs repeats mesh-plan-reads-rs `_zone_row`/`_zone_size` (make them `pub` there);
  owed_reply.rs repeats about 80 lines of `reply_writer.part_facts` from intake_settle.rs (`pub(super)` inside
  intake_turn's private module); change-told-rs copies send-back-rs `minutes_of`/`true_div_million` and a 12-line
  `plain_label`; change_reply.rs repeats about 80 lines of intake_turn.rs's write (fold once it is
  `pub(in crate::units)`); `meshing_standard` is copied in 3 units and `plan_mix` in 2 (confirm_shell's ports); press_kept.rs repeats
  kept_change.rs's private `run_of`, and change-start-rs has its own `delivered_engine` like change-told-rs's.
- check_models.sh no longer replays a chat round: `dc_every_kept_kind`'s second chat call has no tools, so since the
  decision cache keys chat records with their tools it misses on both sides. Give it the same `tools` in
  rust/tools/model_scenarios.py.
- brief-card-rs, brief-checks-rs and brief-labels-rs fail their gates' `size` (and brief-labels-rs `literals`) only on
  dependencies whose gate stamps went stale after d5ac20b3b; re-gate the dependencies bottom-up and gate the three again.
  `map` also shows change-request-rs, send-back-rs, face-reads-rs, build-ledger-record-rs, brief-checks-rs and
  brief-labels-rs stale (seen 2026-12-25 by agent AF).
- A gated crate for Celery's saferepr needs a reference the size gate accepts (a 13-line wrapper makes the port 50x) and
  generated inputs placed in its inputs.jsonl, which auto mode refused an agent; queue.rs is proven by check_queue.sh and
  unit tests against Celery's own output instead.

## Left for the lift itself

- `GET /readyz`: it describes the serving process, including its in-process circuit breakers, which the front
  door cannot see while Python serves behind it. After the lift Rust reports its own.
- The docs, `/metrics` and the static UI (`/health` is in Rust). (Both WebSockets, `/api/v1/ws/{job_id}/stream` and
  `/api/v1/ws/chat/{session_id}/stream`, are in Rust: units/trace_policy.rs and units/chat_push_frame.rs.)
- The startup configuration checks: settings/policy.py refuses to start a hosted environment (`requires_hardened_runtime`)
  with REQUIRE_DURABLE_CHECKPOINTER off or, since main's pen-test fix F-01 (c8f6e8f38), RUN_PYTHON_REQUIRE_SANDBOX set
  false-y (ConfigurationError), and the API logs run_python's sandbox support once at startup. While Python serves
  behind the front door its refusal stops the whole deployment; after the lift Rust has to make the same checks.
