# Handoff

Read [MAP.md](MAP.md) first, then this, then load the `rust-anything` skill (`whole-app.md`).
Decisions: [DECISIONS.md](DECISIONS.md) (ADR-008: autonomous, no go-ahead stops; ADR-007: one heavy
step at a time through `rust/capped.sh`).

## Where the port stands (2026-12-20)

- Branch `rust-port`. Commits as `Raymond-dev-546730 <201197031+Raymond-dev-546730@users.noreply.github.com>`,
  no co-author trailer. The owner wants continuous work: no status stops, no questions (memory: never-stop-to-report).
- Every heavy step through `rust/capped.sh` (CAP_CPU/CAP_MEM env to shrink it); one heavy job at a time, at most one
  background helper agent (2 cores / 3 GB) porting a unit in its own crate.
- Patched rust-anything (0001-0016: literals fixes incl. gated dependencies, keyword-only wrappers, router imports,
  front-door templates): build from `rust/tools/rust-anything-patches/` (README there) and use
  `target/debug/rust-anything` for bridge/record/gate/wire. Its own test binary needs CAP_MEM=6G with
  CARGO_BUILD_JOBS=1 (4G is OOM-killed inside the scope); run `cargo test --lib` (the shadow_replay integration test
  reads a docs file the published crate lacks; 10 TypeScript tests fail on this machine's Node, patched or not).
- Local stack: docker compose project `hexera-record` (Postgres, Redis, MinIO, memory-limited); env file
  `/tmp/claude-1000/s/762642848952/scratchpad/stack/stack.env` (a copy of `.env.example`). `rust/tools/db_reset.sh`
  empties the DB, flushes Redis and loads `rust/tools/seed.sql` (made-up tenant data).
- Recording loop: add requests to `rust/app-cases/http-inputs.jsonl` (destructive ones last) ->
  `rust/capped.sh rust-anything app record . --http --ready "GET /readyz" --ready-timeout 120 --db-reset "$PWD/rust/tools/db_reset.sh" --normalize timestamps --normalize uuids --normalize key-order --inputs rust/app-cases/http-inputs.jsonl --timeout 60 -- rust/tools/run_api.sh '{port}'`
  -> `python3 -I rust/tools/narrow_cases.py rust/app-cases/http` -> `rust-anything app replay .` must be 100%.
  Export `rust/tools/record.env` with the stack env when replaying through the front door (ADR-011).
- Wiring loop: write glue in `rust/app/src/units/<unit>.rs`, then with the stack env exported
  (`set -a; . stack.env; set +a`) run `$RA app wire . <unit>-rs --skip-gate [--route ...all routes of that unit...]`.
- Status: replay 1182/1182 through the front door, fallback 7.4% (1182 cases, 2026-12-22, main at 159177004 #642). Replay the build with
  `rust-anything app replay . --build "$PWD/rust/app/target/debug/run_api"` (without `--build` it replays the original). Routes in Rust and units: see MAP.md. Shared app
  modules: python_api, rate_limit, auth, db, audit, queue (Celery producer, round-trip proven), storage (presign),
  original (proxy: streams bodies, splices WebSockets). Checks: check_rate_limit.sh, check_websocket.py,
  check_celery_message.py, check_download.sh, check_ledger_sync.sh, check_raw_bodies.py, check_stored_files.sh (stored-file bodies byte for byte, 1500 random plots, and none proxied that Rust should answer), check_build_views.sh (a build's 3D view, light grid, spreads, histogram and comparison pictures over random stored views, bodies and kept copies byte for byte; FULL=1 waits out a view never made), check_views_and_spreads.sh (view-shape and spread-records against their originals), check_model_spec.sh (the three spec units chained as the app chains them; FULL=1: 4 million calls), check_brief.sh (the brief's prompt, answer and rows chained), check_repair_writes.sh (the admin repair writes as rows), check_cors.sh (CORS with a named origin list), check_geometry_service.sh (ADR-012: faces/at through the front door and runtime/geometry_service.py against the Python API alone), check_gate.sh (the X-API-Key gate with MESH_API_KEY set; a non-ASCII key is Python's 500, so it is proxied; one transport difference left on purpose: hyper drops a header value's trailing whitespace that uvicorn keeps), check_models.sh (rust/model-inference against a fake provider: 64 scenarios, 34 configuration checks), check_erasure.sh (the account erasure as rows across every table it touches), check_auth.sh (`POST /auth/session` with tokens that verify: its own RSA/EC keys and certificates served locally through the optional `FIREBASE_CERTS_URL` (blank = Google's), Python's verdicts on ~1800 signed, forged and mutated tokens plus base64, certificate and RSA-block readings against `firebase_token.rs`, then four profiles (open, `MESH_API_KEY` set, signup closed, certificate endpoint down) as answers, rows, audit lines and the exact requests left to Python), check_review.sh (the review read with CAD_REPAIR_REVIEW_ENABLED=true), check_geometry_files.sh (the stage's stored check files with ), check_uuid_errors.sh (4442 strings: pydantic-core's UUID verdicts and texts), check_standard.sh (the meshing standard with words: random seeded saves, canned and failing provider answers in three decision-cache modes, a trickling stream past the save's 60 s; answers, rows, provider requests, Redis keys, rate-limit counts, telemetry and decision-cache records; the reading and the page's lines made in Rust; NS_ROUNDS rounds against a front door with no GEOMETRY_SERVICE_URL), check_api_keys.sh (key callers: mix, gated and limits profiles; answers, rows, per-table write counts, audit lines, Redis rate-limit counts per identity), check_open_diffs.sh (escaped socket and HTTP paths, tickets for rows whose model read raises, meshing-standard saves whose lines only Python draws, bodies over 1 MiB, no model layer; 218 asked), check_redis_tls.sh (rediss against a TLS-only Redis), check_stdlib_uuid.sh (15466 strings: CPython 3.12's `uuid.UUID(str)`, which handlers such as admin_ops._parse_job call, against `validation::stdlib_uuid`; non-ASCII is Python's), check_validation.sh (19834 requests FastAPI judges through the app's own routers, credentials overridden and the endpoint call stubbed: the Rust validator must give the same 422 body byte for byte or the same accepted values, or leave the request to Python), check_stripe.sh (billing on, against `rust/tools/fake_stripe.py`: checkout, packs, plan change, portal, admin invoices, meter sweep and signed webhook deliveries; answers, rows, Stripe's request log and which requests were left to Python). The Python gateway takes an optional `STRIPE_API_BASE` (blank = Stripe's API), added for that check. `validation.rs` holds FastAPI's 422 for refused parameters: `uuid.UUID` path ids parse as pydantic-core's uuid 1.16 does (an accepted spelling is canonicalised before the handler; a refused one is counted, the credential's refusal wins, then the 422), via `path_uuids`/`ids_alone`/`refused_for_owner`. It also models a route's whole signature (`spec`, `check`, `values_for_owner`; `billing_service::admin_values` behind `admin_dep`): pydantic-core 2.33.2 lax rules for str (length in code points), bool, int (with gt/ge/le), uuid and string `Literal` fields, `Model | None = None` bodies, defaults, missing fields, Starlette's query parsing (last value wins), and `json.loads`' refusals as CPython 3.12's C scanner words them (`validation/py_json.rs`; `json_invalid` answers before the credential). Left to Python: non-JSON content types, escaped paths on routes with path parameters, ints past 64 bits, NaN/Infinity, lone surrogates, and the int strings where pydantic-core strips leading zeros and underscores before a sign (`"0-5"` is -5). Add a route by adding its spec and its cases to `check_validation.py`. Shared layers in `main.rs`: `not_found` (Python's plain 404 for a path no Python route serves; table generated by rust/tools/gen_python_routes.py, regenerate it when a route is added), gzip, and `cors_like_starlette` (Starlette's CORSMiddleware on Rust answers; the blameless 500 gets none, as in Python). Every glue 500 is `python_api::server_error` (Python's blameless body, and none of the security headers: Starlette
  answers an unhandled exception outside the app's middleware; an HTTPException 500 keeps them); every body is rendered as FastAPI
  renders that route: `python_api::json` (pydantic-core floats: annotated routes, nearly all) or `json_dumps`
  (`json.dumps` floats: JSONResponse and unannotated routes; classify a route by its OpenAPI 200 schema: empty means
  dumps). The recorder compares numbers by value; rust/tools/check_raw_bodies.py compares their text.
- Every check script and run_api.sh need `HEXERA_RECORD_ENV` (the recording stack env file) and write their logs and evidence under `${CHECK_TMP:-${TMPDIR:-/tmp}}`; none names a session folder. /tmp on the owner's machine is RAM (tmpfs): set `CHECK_TMP=~/.cache/hexera-port/checks` and keep cargo targets on disk (rust-anything's build is in `~/.cache/hexera-port/ra-src`).
- Recording env: `stack-record.env` = stack.env without `MINIO_SECRET_KEY` (the settings default `minioadmin` signs the
  same; the recorder refuses a recording holding a secret's value). Export it and point `HEXERA_RECORD_ENV` at it.
- Pattern: when Python's side effects depend on stored state (a reap, a stop), peek at the row BEFORE counting and
  proxy those cases; the rest are answered here.
- Next (2026-12-20; rust/REMAINING.md has every route left by blocker, rust/PORT_MAP.md the measured units):
  1. No unit is parked. `/repair/report.html`, and every builds route are in Rust (`units/build_ledger_record.rs`,
     `units/build_views.rs`; the light grid needs `GEOMETRY_SERVICE_URL`, else it is Python's). Next: the intake (step 3): `contracts/model_spec` is ported (spec-fields, spec-edits,
     spec-card, spec-file); `brief_reader`'s pure parts are ported (ask-words, brief-prompt, brief-rows); `model_spec_reader`'s are too
     (spec-rules, spec-fills; its `read` is the model call, for the agents). Then `measured_choice`, the rest of `fea_check`, `executor`, `message`, `agent`.
     The checker reads at most 20 path crates per port: before adding a dependency, count the closure (shared Python-value
     helpers live low: `str.lower` in display-names-rs, `dict()` and friends in `turn_rs::port::dicts`, so a port need not
     take unit-clarification for them). A split module must not reuse an existing file's name: look first (mesh_as.py exists).
  1a. WS /api/v1/ws/{job_id}/stream is in Rust (units/trace_policy.rs: ticket or headers, the owner's job, subscribe then
     replay the event log after `since` up to its last closing, live events with the 5 s silence check and the session
     cap, each event projected for the trace mode in force; a refusal before accepting is Starlette's HTTP 403).
     check_job_stream.sh opens each socket on both servers over random event logs and live publishes: frames and close
     codes identical. POST /api/v1/chat/engineer/{session_id}/stop is in Rust (units/engineer_state.rs;
     check_engineer_stop.sh). The chat stream (/api/v1/ws/chat/{session_id}/stream) is in Rust
     (units/chat_push_frame.rs over chat-push-frame-rs; check_chat_stream.sh: random push sequences on both servers at
     once, keepalive, queue, client protocol errors, handshake shapes, a 7 s session cap).
  1b. Main #635 and #636 (merged 2026-12-21/22): every #635 route but one is in Rust - .../builds/{n}/details, /quality,
     /stage-views/{build_id}/{name} and /graph, .../studies/{id}/graph (a running study's goes to Python: get_study reaps
     it) and .../pictures/{name}.png; check_build_views.sh and check_build_graph.sh (1400 graphs over random traces, event
     logs, checks and stage-view indexes) agree. Left: POST .../chat/card/{sid}/save (card_form's edit_form, card_press,
     card_rule). #636 deleted offer_yes (its crate went with it) and flow_conditions' sentence/sizing_words/without, and
     added build_ledger_record.engine_words (ported; every build the API returns carries it).
  2. The geometry service (ADR-012, accepted): served by runtime/geometry_service.py, called by rust/app/src/geometry.rs,
     each function checked against the in-process call by check_geometry_service.sh (48 requests). Done: face_at and
     face_among (both faces/at routes; ADR-012 amendment, 2026-12-24, owner: "yes port face_at pinned": they left the
     service: Rust computes the face itself (face-map-read, face-hits-rs) against a Python reference with OpenBLAS
     pinned to Haswell (rust/RULES.md). Python's own answer depends on the CPU's kernel - ddot differs between
     Haswell/Zen and SkylakeX/Cooperlake, dgemv between Sandybridge and Haswell - so the pin defines the reference. The
     service stays only as the fallback for Mid_ patches, odd maps and answers holding NaN, +-inf or -0. The Python API
     and worker images should set `OPENBLAS_CORETYPE=Haswell` so their fallbacks agree (a deploy step for a human); the
     pin depends on numpy 1.26.4 / OpenBLAS 0.3.23 and must be re-recorded on an upgrade. Checks: check_faces_at.sh,
     check_face_map_read.sh), the card's restage (`stage_of`, returning Python's JSON text, and `draw`) and the
     confirm's `user_openings` (2026-12-24, units/card_stage.rs and confirm_check.rs; with no service those requests
     are Python's before counting, with the service down they are handed over), wall_map.payload (Thickness),
     plan_sizes.next_payload (Sizes), model_spec.view
     ("Your model", GET .../check/model), upload finalize (upload_evidence: the stored object read back and checked
     by the service in its own staging, then start_scout; Rust keeps the intent, the store stat, the adopt transaction
     and the greeting; check_upload_finalize.sh: 25 steps with real STEP/STL files, rows, objects, markers and Celery
     messages identical), and the stage's main read GET .../check with the check on (the service runs
     get_check's own body for the caller Rust resolved; its pure pieces - time_boxed, progress_view, stage_route,
     fea_view, unit_suggestion - are still Python and are units to port). POST /api/v1/upload/step-file is in Rust the same
     way (upload_check, streamed to the service with geometry::call_raw; Rust reads one multipart shape, the single
     file part browsers and HTTP libraries send, and leaves every other shape, assembly `parts` included, to Python;
     check_upload_step_file.sh: 21 steps identical, objects and ETags included, 5 left to Python as expected; a part
     header line past python-multipart 0.0.31's 4224 bytes is Python's 400 (`upload_step_file::HEADER_LINE_MOST`, also
     used by chat attachments); check_validation.sh judges 528
     multipart forms). Rust does not leave the empty JOBS_DIR/<session_id>/ folder Python's route leaves. Deploy notes for the service: upload_evidence is bounded at 3600 s; if the service
     cannot be reached for start_scout the upload still stands (as in process) but no pending marker is written. GET .../check/parts waits for the intake agent (step 3): it writes the reply owed. Putting the service in the worker image and deploying it is a human's step.
  3. The agents over rust/model-inference (ADR-004: plain Rust state machines): the intake agent first (chat
     message, card, history), then the engineer; each checked against canned provider answers. Started 2026-12-24:
     units/message_runs/intake_turn.rs holds `reply_writer.write` over rust/model-inference (`call_chat_model`, two
     tries, the truth check's one correction, the fallback) for a note with no part views, model spec or parts table;
     the next kept-route replies (while_checking, unit_holds, change_reply.written, plan_reply.say) reuse it once the
     part facts (reply_writer.part_facts / _check_facts) are ported. Live check: rust/tools/check_intake_turn.sh (the
     intake route does not stream: script it with JSON bodies, not r_stream; clear decision-cache/ between the two
     sides, AI_DECISION_CACHE=reuse). Map and progress: /home/raymondl/.cache/hexera-port/checks/intake-map.md.
  4. Before the lift: present the obligation registry's out-of-scope families (engines/, cad/, the frontend,
     devtools, tests) to the owner for their waive/attest decision; the agent never waives (whole-app.md rules).
- Open design: synchronous geometry calls from Rust (upload finalize reads the CAD with OCP in the API today).
- Open (found by check_auth.sh, 2026-12-20): hyper trims a header value's trailing whitespace, uvicorn's httptools
  keeps it, so `X-API-Key: <key> ` matches `MESH_API_KEY` in Rust and not in Python alone (behind the front door Python
  sees the trimmed value too). It applies to every header credential `auth.rs` compares (`X-API-Key`, `X-User-Sig`).
  Pen test C-08 (merged 2026-12-24): Python compares `X-API-Key`, `X-User-Sig` and `X-Admin-Key` as bytes
  (`security.secrets_equal`: the UTF-8 of the header's latin-1 reading against the setting's), so a header beyond ASCII
  is a wrong credential (401; the admin key's audited 403), not a 500. `auth::secrets_equal` does the same;
  `/auth/session`, every header-credential route and the admin key answer it in Rust (check_auth gated-text,
  check_api_keys gated/text). `auth::compare_raises` remains only for a `USER_TOKEN_SECRET` that is not UTF-8 (Python
  cannot make the signature: its 500); units that decide with `left_to_python` hand those over, the others
  (auth_session, admin, counted 422s) do not (a misconfiguration; check_api_keys rawsecret). A socket handshake with a
  header byte past 0x7F is dropped by uvicorn's websockets with no answer; `plain_handshake` hands it over and, when Python
  sends not one byte back, the front door drops the client unanswered too (`original::Cuttable`, `cut(peer)` from
  `websocket()`; check_chat_stream.sh / check_job_stream.sh `handshake-latin1*` assert Python's own no-answer).

## Merging main into this branch

1. Merge, then compare every definition on main with the branch (a moved or split Python function must carry main's change).
2. Do step 1 by definition, not by line: where the branch still holds the common ancestor's text of a function (also when it moved
   to another module) take main's, and decide only the rest. Then `rust-anything map .` lists the units whose original changed. For each, in dependency order: `refresh` when a signature
   changed, `record --again`, port the change, `build`, `diff`, `gate`. A crate whose original is gone is deleted with its check.
3. Regenerate what is generated: `rust/tools/check_generated.sh` runs `gen_engine_specs.py`, `gen_engine_tables.py`,
   `gen_python_routes.py` and `gen_export_columns.py` and fails when any output changed (it leaves the new files in place).
   Skipping this is silent: after main #646-#662 an outdated `python_routes.rs` made the front door answer two new Python
   routes (`/check/stop`, `/chat/card/{sid}/change`) with its own 404. Then compare every wired route with Python's route list (a route main removed must leave the app too).
4. Migrate the recording database (check first that the target is the local container), take retired settings out of the recording
   env (`settings/inventory.REMOVED`; Python refuses to start on one), `app record` with only the stack env exported
   (`record.env`'s admin key in the recorder's own environment makes it refuse to save), `narrow_cases.py`, `app replay`.
5. Every `rust/tools/check_*.sh`. A check that names a function main deleted fails or reports a missing attribute: update it.
6. Settings the Rust side reads that Python no longer does are a difference (a stale value stops Rust and not Python).

## Shared Rust helpers (use these; do not copy them)

queue.rs publishes through queue/publish.rs: kombu 5.4's Connection.ensure over Redis (any redis-py error, error
replies included, is retried once after collect() and up to four new connections 0/0.2/0.4 s apart; the second failure is
raised; a connection not made yet is tried for 10 s at 2/4/6 s), Celery's producer pool (LIFO, 10, each producer owning
its connection, declarations and BrokerState bindings), the declare transaction parsed as redis-py does, and Err =
"OperationalError: <redis-py str(exc)>" as callers store f"{type(exc).__name__}: {exc}". check_queue.sh compares it with
Celery's own apply_async against a scripted Redis (12 scenarios). The leftovers are listed in publish.rs's module doc.

A float's `repr` is `py_compat::repr_float` (crates that cannot take py-compat use `registry_rs::port::repr_float`, the
one shared copy, same rule); both take Python's shortest round-trip digits as `py_compat::shortest_e` does: the nearest
spelling at `{:e}`'s length (`{:.n$e}`, ties to even) when it reads back, else `{:e}` itself (at a power of two only
`{:e}` does).
pydantic's float in python_api.rs uses the same digits. Do not write another float repr.

`units/run_dispatch.rs` is the one `pipeline_run.dispatch` on Celery (validate, keep payload, kombu message, mark_launched)
plus `kept_payload` (a stored dispatch payload as `dict(x or {})` reads it) and `celery_writes` = `queue::writes_exactly`.
queue.rs takes values in the store's marker form (`$int`, `$num`, `$utf16`/`$codepoints`, `$object`) and writes them as
Celery 5.4 / kombu 5.4 write the Python value, in `saferepr` (counted in code points) and in the body; any other marker is
refused before anything is written. Callers decide with it before counting. Its `saferepr` returns a Value: a `$utf16`
when the repr holds half of a surrogate pair, which `stored_json::dumps` escapes as kombu does. Do not re-parse a queue.rs
envelope with serde_json. opus_turn.rs `enqueue_talk` sends the engineer_talk task through `queue::apply_async`
(2026-12-24); `fit` foresees the talk task's kwargs (`talk_foreseen`: built by `talk_kwargs` as `ask_with` builds them,
then `talk_send`/`queue::writes_exactly`) and hands a message whose kwargs queue.rs would refuse to Python before
counting. `queue::message` is test-only; the app publishes through `apply_async`.

`turn-rs` holds Python's values: `py_str`, `py_int` (complete), `number` (`float()`), `equal` (`==`), `at` / `at_or` / `text_at` /
`either` (`v.get(key)` and its `or` forms, with Python's errors), `items` / `mappings` (`for x in v or ()`), `general` (`:g`), `commas`
(`:,`), `joined` (`" ".join(s.split())`), `lone`, `capitalize`. `said-kind-rs`: `Words` and `fold` (a Python pattern under
IGNORECASE), `get`. `engine-text-rs`: `translate` and `compile` (a case-sensitive one). `reply-did-rs`: `own_dict` (`dict(v)`), `or_empty`.
`reply-rules-rs`: `dumps` (`json.dumps(ensure_ascii=False)`). Import them from there, not through `plan-talk-rs`: the checker reads
at most 20 path dependencies, counting those of dependencies.

Debt (2026-12-22): ports that take chat text carry a lone surrogate (half an emoji, which json.loads accepts) as a
stand-in code point U+10F800+k, each with its own ~40-line copy of the helpers (card-form-edit, executor-case/engine,
message-runs/words, agent-messages/runs/case, fea-check); a str really holding U+10F800..U+10FFFF is refused there. The
same goes for json.dumps(sort_keys=True, default=str) and str.title copies. Moving them into one gated shared crate (turn-rs
has ~180 lines of room) and taking the copies out is the next refactor; card-rules-rs needs it to fit its size limit.
The job socket (units/trace_policy.rs) meets the same limit: a trace event or final_result really holding
U+10F800..U+10FFFF ends the Rust socket with 1000 where Python sends it.

The cancel's Opus branch (2026-12-23) is checked against a refused talk publish only (WRONGTYPE at the queue key, set
by check_cancel.sh); a broker that refuses connections is not checked, as it is the same Redis the rest of the cancel
uses. The talk task's own Redis commands are not compared (kombu declares the queue once per pooled connection and
forgets it after a failed publish, so where a refused publish fails depends on the process's history); the queue's
contents are.

The create-only write is storage::create_if_absent (If-None-Match, the x-goog fallback, GCS's GOOG4 path through
goog4-rs); it has run only against local MinIO: prove its GCS branch in a personal environment before relying on it. Unlike Python's minio client it does not create a missing bucket
(`_ensure_bucket`, a local convenience) and signs the body's sha256.

Open differences found by the socket work (2026-12-23), for the lift:
- Redis (2026-12-24, B-08 later that day): every site uses rust/app/src/redis_client.rs. The URL is settings/providers.py's
  `redis_connection_url()`: REDIS_URL plus stripped REDIS_PASSWORD plus the REDIS_TLS scheme, through rust/redis-connection-rs
  (gated exact, 2803 cases). Under REDIS_TLS the TLS options go where Python sends them: redis-py `from_url` kwargs (URL query
  keys win), kombu `broker_use_ssl` (a URL with any `ssl_*` key replaces it whole), and Celery `redis_backend_use_ssl`
  (satisfies the backend's `ssl_cert_reqs` rule). The CA file is added to the platform roots, as `create_default_context`
  adds it. Read as redis-py 5.2.1's `parse_url` / kombu's reading. A refused URL or setting (bool_env error, a value that is
  not UTF-8, `connection_url` raising, Celery env overrides, a backend db or port Celery refuses) sends every request to
  Python. Pools per profile; own rustls TLS. Main #698 (2026-12-25): the asyncio client gets `ssl_cert_reqs` as its string
  (`async_ssl_options`), so under REDIS_TLS it connects as the blocking client does; redis_client.rs follows. Every
  connection is set up as redis-py sets it up (`redis_client/py_conn.rs`: AUTH, the health PING when due with its recursion
  ending in `RecursionError`, CLIENT SETINFO redis-py 5.2.1, SELECT), and its errors keep Python's class, name and words
  (`redis_client::py_error`, TLS in OpenSSL's words). queue.rs models Celery's result backend: SUBSCRIBE before each
  publish, `_reconnect_pubsub` retried 20 times over about 19 s, UNSUBSCRIBE after (`queue/backend.rs`); check_queue.sh
  compares 27 publish scenarios command by command. Left: Celery's backend is per thread, Rust's per process. REDIS_TLS without a CA file: startup.py's
  ConfigurationError stops Python and therefore the front door; no Rust check yet (lift item). Checks: check_redis_pool.sh,
  check_redis_tls.sh (10 + 16 phases, 3 startups), check_redis_compose.py with the parse and composition tables in
  redis_client/tests.rs (1218 combinations). Left: a server's close seen through the connection task, whole-reply timeouts,
  the broker's PING at checkout only, webpki vs OpenSSL certificate rules, no 10-connection cap on the broker pool,
  SSL_CERT_FILE loaded alone by rustls-native-certs.
- Env numbers (python_api `int_env`/`float_env`) read text as CPython 3.12's `int()`/`float()`:
  `_PyUnicode_TransformDecimalAndSpaceToASCII` (any script's decimal digits, non-ASCII spaces), then only the six ASCII
  spaces stripped (never `\x1c`-`\x1f`), the repr in the message (`%.200R` for int); `number_tests` holds 24 cases
  from the venv's CPython. Left: an int past 64 bits is an Err (Python reads it); a non-UTF-8 value reads with U+FFFD
  (only the message differs).
- `storage::upload_held(key, data, content_type)` stores held bytes as `MinioStore.upload_file` does (minio-py 7.2.11
  `fput_object`: one PUT up to 5 MiB, else 5 MiB parts, the content type on the PUT or the initiate, parts with none,
  a failed step aborting). Left: a complete-multipart answered 200 with an `<Error>` body is a failure here and
  success to minio-py (carried from `upload_range`).
- uvicorn hands any request with `Connection: upgrade` + `Upgrade: websocket` to websockets whatever the route;
  Rust-answered HTTP routes answer it as plain HTTP, and `original::is_websocket` reads `Upgrade` alone.
- Escaped paths (`%2F` and the rest) on both sockets go to Python (Starlette matches the decoded path); the HTTP units
  decode their parameters as Python does (check_open_diffs.sh: 96 escaped requests agree).
- rate_limit.rs (main #701): buckets are counted narrowest first and stop at the first one over its limit (a limit of 0
  is skipped; Redis is not contacted when every limit is 0). /auth/session is counted per end-user address
  (`x-hexera-client-ip`, believed only when the last x-api-key is MESH_API_KEY's raw bytes; latin-1, stripped, no comma,
  at most 64 characters) at RATE_LIMIT_AUTH_PER_MINUTE, and fails closed with 503 on any store error; other routes fail
  open. Exempt and auth paths are matched on the decoded path. Checks: check_rate_limit (sign-in phases), check_auth
  `limits`/`store-down`, check_api_keys `signin_cases`. Open: the body-size 413 (validation.rs) and auth_session's token
  verification run before counting, where Python's limiter counts first.
- Refunds (rate_limit.rs): Python never refunds. A refund now gives back only the keys `enforce` incremented, through a Lua
  script that never makes a negative or TTL-less key; every unit refunds with a clone of the plan
  `enforce` counted with (a re-plan on a rebuilt `Request` would lose its ConnectInfo and give back the wrong address
  key), and for a key also the plan window `auth::resolve_counted` INCR'd (`auth::give_back`); check_opus_message.sh,
  check_chat_history.sh and check_api_keys.sh (edges) compare the counts. The limiter reads the last credential header, as
  Python does. The limiter's connections come from `redis_client`'s pool (check_redis_pool.sh, check_rate_limit.sh's
  slow store). An INCR that times out but lands is not given back on a later
  hand-over; a give-back that fails leaves a double count (logged).
- units/study_engine.rs holds the study engine (rows, pushes, pool, worker_failed, reap, stop, retire); its `foresee_read`
  and `foresee_stop` simulate a reap or stop and its hooks before counting. The round/study hooks run in Rust
  (units/study_wake.rs, units/family_end.rs), also when a broker refuses a pump's publish and `worker_failed` settles;
  a step only Python makes is logged and skipped before anything is written. A Rust-answered settle leaves the Python
  child's workspace hooks unloaded: checks that need them warm must use a read Rust hands over (check_card_press.sh
  warms with a build kept as text). Race only: one clock reading serves nested reaps, and busy/chat state can change
  between the foresight and the wake.
- storage.rs accepts only minio-py's 200/204/206 (GCS 200/201); minio-py's urllib3 retries a 5xx up to 5 times, Rust does
  not (the create-only write tries 3 times).

## Boundary facts that shape the next units

- `storage::read_object` (a GET) says `ObjectNotFound` only for an XML error coded `NoSuchKey`/`NoSuchObject`, as
  `MinioStore.get_bytes` does: a missing bucket's 404 is `NoSuchBucket`, a `StorageError` (Python's 500). A HEAD
  (`stat_object`, `exists`) has no body, and minio-py names every 404 on it `NoSuchKey`, so a 404 there is not-found.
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

- `tests/unit/workspace/test_build_graph_detail.py::test_every_step_carries_its_own_detail_from_the_records` fails on
  main #635 itself (it expects no `units` on the check detail; the code keeps them). Also failing on main before #635:
  `test_shell_requirements.py` (2), `test_meshing_standard_routes.py` (1), `test_shell_local_truth.py` (1),
  `dev/test_repair_corpus_meshing.py` (1). The slow engineer tests pass in 2-6 minutes; give them `LIM=600`.
- `make lint`: 21 ruff errors in 13 files (`tests/ui/*`, two `src` files).
- `make typecheck` with the full venv: 3 new errors (`runtime/shell_ai_entry.py`,
  `render/user_look.py`, `render/surface_extras.py`).

## Security notes for the audit (found while porting; behaviour kept as Python's)

- Sign-in, the uid path: fixed by main #701 in both languages. auth_session.rs refuses a uid whose token email
  differs from the stored email (strip().lower()), verified or not, as LinkRefused (check_auth open/closed
  `address-*`); not checked on the IntegrityError re-read path, as in Python.

## Checks to run after changing a Python original (2026-12-20)

- `rust-anything map .` (about a minute) lists every port whose original changed, imports included. Moving code out of
  `engines/base.py` made seven recordings stale (registry, vocabulary and others import it); the gates of those crates
  had not been run again, and the first sign was an unrelated `literals` failure higher up. Re-record what it lists,
  then gate those crates and everything built on them.
- `gate` vouches for at most 20 path dependencies, indirect ones counted (`MAX_PATH_DEPS` in rust-anything's
  `src/gate.rs`). `approval-rs` stands at 19 and `admission-token-rs` at 18, so a unit above them (flow, message, the
  agent) will pass it. The limit makes sure nothing goes unread; raising it is a change to the checker, so it is the
  owner's decision, not a port's.
- Number text and parsing: a float exactly between two shortest spellings prints the even one in Python (Rust rounds it
  up), `float()`/`int()` strip what `str::trim` strips but never U+001C-U+001F, and `x ** 2`/`x ** 0.5` are C's `pow`
  (`domain_extent_gate_rs::port::pow`), not `x * x` or a square root.

- A dict as the bindings send it: only the names in vocabulary-rs's `marker` are markers (`{"$tuple": [...]}`); any other
  `{"$x": ...}` is the user's own dict, and one that reads like a marker crosses as `{"$object": {...}}`. Read dicts with
  `items_of`/`get_in` (unit-clarification-rs) or `dict`/`iterate` (ground-plane-rs), and give a dict built from the user's keys
  back through `dict_value`. Never test for a `$` by hand: a reviewer found that dropping such a dict let a run differ from
  what was approved.
- fancy-regex stops after a million steps and answers an error; a port that takes it for "no match" is wrong without a word
  on a long message. Compile through engine-text-rs's `compile` (no limit), and run `rust/tools/check_long_texts.sh`, which
  makes recorded calls again with 400 KB around the sentence, for every crate that uses fancy-regex.
- For a module of many IGNORECASE word patterns use said-kind-rs's `Words` and `fold`, not engine-text-rs's `translate`:
  spelling out Python's `\b` puts every pattern on fancy-regex's slow path (0.3 ms a message against 0.03).
- The optimised tool (`cargo build --release` in the patched ra-src, LTO off) gives the same verdicts as the debug build and
  makes `bridge`, `record` and `diff` many times faster.
- `literals` counts arguments as well as answers, and looks inside other ports' long word lists and message templates: take
  test sentences from the repository's own tests only after varying the ones another port spells (a second inner space).
- **Before the lift:** a value nested about 7000 deep ends the process (a stack overflow in the bindings or serde, found by the
  review of user_notes) where Python's own limit answers with an error. The standalone app must bound the depth of a request
  body and of stored JSON before it is parsed.
- Run unit tests from a separate worktree at the commit under test (`git worktree add --detach <dir> HEAD`, PYTHONPATH its
  src): a run in the working tree reads half-made edits. Known failures at the branch point: tests/unit/architecture (6),
  tests/unit/hygiene (architecture_boundaries 1, architecture_fitness 1, rulebook 3, publication_context_resolver 5,
  mypy_baseline_ratchet), test_standard_questionnaire (32) and test_typed_answers_said_back (4), the last two for want of the
  local database's password.
- Compare numbers with `equal` (admission-token-rs) and a time with `compare` (engine-selection-rs): Python compares an int
  with a float exactly, not through f64.
