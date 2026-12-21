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
| 4 | Record the app (`app record --http`) | done 2026-12-20: 516 cases, original replays 516/516 |
| 5 | Front door (`app front-door`), replay 100% | done: `rust/app` (axum), replays 636/636; fallback 80.2% |
| 6 | Port units wave by wave | in progress (leaf files first) |
| 7 | Lift, prove, cut over | open |

## Front door

`rust/app` owns the API entry point and proxies what is not ported to the Python API. Shared pieces every
Rust route uses: `python_api.rs` (security headers, JSON responses, settings readers with Python's parsing)
and `rate_limit.rs` (the Python middleware's buckets in the same Redis keys; Rust counts only what it
answers). Routes in Rust: `GET /api/v1/client-config`, `GET /api/v1/projects`, `GET` and `PATCH /api/v1/projects/{session_id}`, `GET /api/v1/credits`, `GET /api/v1/credits/history`, the three API-key routes, the organisation view and repair settings, the direct-upload start, billing plans and subscription, admin activity (with `admin_dep`'s
refusals and audit line). `storage.rs` presigns
URLs as minio-py does (SigV4 query, public endpoint). `audit.rs` writes
`application/audit.py`'s stdout line. `queue.rs` enqueues for the Python workers in Celery protocol 2 on the same
Redis queues (envelope captured from a real `apply_async`; round trip proven by `rust/tools/check_celery_message.py`,
which decodes a Rust-written message with Celery's own consumer). Also `db.rs` (Postgres pool from the
same settings) and `auth.rs` (`resolve_principal` for header credentials; bearer API keys still go to Python,
decided before counting so nothing is counted twice). Rust answers go through Starlette's GZip rule (>= 8192 bytes: `Vary`, gzip when accepted; checked against Python
with `Accept-Encoding: gzip`, decoded bodies and headers equal). The proxy streams request and response bodies (90 MB upload checked through it) and splices WebSocket
upgrades to Python (`rust/tools/check_websocket.py`: same stream and same refusal as Python directly).
Rate limiting is proven by `rust/tools/check_rate_limit.sh` (same 429 onset as Python alone, mixed Rust and Python
routes; ADR-011 raises the limits for recordings). Replay: `rust/capped.sh rust-anything app replay .`
(local stack: `rust/tools/db_reset.sh`, `rust/tools/run_api.sh`).

## Units

Units are single files bridged on their own (`bridge <file>`), leaves of the service layer first.
The analysis sees `src/meshpipeline` as one tangled unit, so file units need `--force` (ADR-009).

| Unit | Crate | State | Notes |
| --- | --- | --- | --- |
| `artifact_keys.py` | `rust/artifact-keys-rs` | **done**: gate passed (4688/4688 recorded, 673 fresh + 1050 perturbed held-out) | `held_keys` kept in Python (unbounded on huge ints); port it with `application/privacy_service._erase_bytes` |
| `errors.py` | `rust/errors-rs` | **done**: gate passed with rust-anything + patch 0001 (390 recorded, 75 held-out) | `FailureClass`, `SystemFailure`, `classify_exception`, `classify_api_failure`, `is_database_busy`, `record_dead_letter` kept in Python |
| `contracts/element_words.py` | `rust/element-words-rs` | **done**: gate passed (296 recorded, 65 held-out) | Pattern translated to Python `re` semantics: IGNORECASE classes (`i`~`ı`/`İ`, `s`~`ſ`, `k`~Kelvin), Python `\w`/`\b` |
| `contracts/mesh_purpose.py` | `rust/mesh-purpose-rs` | **done**: gate passed (36 recorded) | |
| `contracts/review_outcome.py` | `rust/review-outcome-rs` | **done**: gate passed (227 recorded, 64 held-out) | `ReviewVerdict`, `ReviewExecution` enums kept in Python |
| `contracts/display_names.py` | `rust/display-names-rs` | **done**: gate passed (565 recorded, 165 held-out) | |
| `contracts/geometry_units.py` | `rust/geometry-units-rs` | **done** (2026-12-21): gate passed, 260/260 recorded with messages compared | `parse_unit_value` (a plain-data adapter `parse_unit` now wraps in `LengthUnit`) and `scale_to_metres`; the enums and dataclass stay Python. `repr` from vocabulary-rs (gated) |
| `contracts/one_click.py` | `rust/one-click-rs` | **done** (2026-12-21): gate passed, 1071/1071 recorded with messages compared, 100% of lines | INT-tmp45/46: the one sentence and click that settle a stop. `str()`/`split()`/`upper()`/`lower()` as CPython 3.12 applies them (the Kelvin sign lowers into "mark"); check_one_click_text.sh compares the label's capital on every code point |
| `contracts/true_size.py` | `rust/true-size-rs` | **done**: gate passed (91 recorded, 41 held-out) | `SizeVerdict`, `judge` kept in Python (return a dataclass). `float()` of non-ASCII digit strings not ported (ASCII only) |
| `contracts/body_names.py` | `rust/body-names-rs` | **parked**: 1444/1444 recorded, 331 held-out match; clippy, tests pass; gate fails only `size` | Uses `rust/py-compat` (Python str/repr, truthiness, iteration; 370 counted lines) and `rust/py-re` (`re` semantics, split out 2026-12-20 so units without regexes do not carry it); the gate counts both against each small unit. Waiting on the owner decision below |
| `contracts/api_key.py` | `rust/api-key-rs` | **done + wired** (`GET`/`POST /api/v1/api-keys`, `DELETE /api/v1/api-keys/{key_id}`; mint, insert, revoke and audit lines in the glue): gate passed (515 recorded, 164 held-out) | `hash_secret`, `secret_matches` (constant-time, Python's non-ASCII `TypeError`); `mint` (random) and `parse` (returns a dataclass) kept in Python |
| `contracts/intake_formats.py` | `rust/intake-formats-rs` | **done + wired**: gate passed (1345 recorded, 332 held-out); answers `GET /api/v1/client-config` in the front door | Dataclass/enum-returning lookups kept in Python |
| `application/projects.py` | `rust/projects-rs` | **done + wired**: gate passed with patches 0001-0005 (583 recorded, 168 held-out); answers `GET /api/v1/projects`, `GET/PATCH /api/v1/projects/{session_id}`, `GET /api/v1/chat` (the conversation list), `GET /api/v1/chat/attachments/{session_id}/{attachment_id}`, `GET /api/v1/simulation` (run list shares its review and mesh-kind logic), `GET /api/v1/simulation/{job_id}[/surface, /section.bin, /repair/surfaces, /repair/report.json, /report.html, /surface.vtk, /signoff.html]` (the job status read and the stored payload reads: `units/job_status.rs`, engine facts generated by `rust/tools/gen_engine_tables.py`; final-result-rs, delivery-manifest-rs, repair-goal-rs, change-request-rs, mesh-report-rs, vtk-export-rs, signoff-report-rs; check_stored_files.sh 24/24 byte-identical), `GET /api/v1/geometry/{session_id}/check/skin`, `/edge-health`, `/parts/model`, `/parts/{name}.png` (the stored check files handed through: `units/geometry_files.rs`; check_geometry_files.sh with the check on; `{name}.png` needs patch 0015); with `GEOMETRY_CHECK_ENABLED` off, `GET .../check` (`{"status": "off"}`), `/plan-sizes`, `/thickness`, `/shell-surface` and `POST .../check/retry` answer here; with it on they are Python's, `GET /api/v1/simulation/{job_id}/review` (the per-defect review read: `units/review_read.rs`; check_review.sh with the review on), `POST /api/v1/simulation/{job_id}/cancel` (only the outcomes that change nothing, decided before counting: `units/cancel_read.rs`; a job still going is cancelled by Python), `POST /api/v1/simulation/{job_id}/review/decision` and `/review/run` while per-defect review is off (their 409; with it on, Python decides and re-runs), `GET /api/v1/simulation/{job_id}/artifacts/{artifact_id}/download` (signed attachment link, life scaled by size, unsized rows measured with a signed HEAD; check_download.sh SAME) | Glue `rust/app/src/units/projects.rs` holds the SQL (as SQLAlchemy compiles it), `group`/`run_item`/`mark`, `review_outcome_of`, `mesh_kind_of`; proven by replay against `rust/tools/seed.sql` |
| `api/pagination.py` | `rust/pagination-rs` | **done + wired**: gate passed (132 recorded; `encode_cursor` recordings reach only its error paths because the recorder passes `$datetime` input markers as dicts); answers `GET /api/v1/credits`, `GET /api/v1/credits/history` | `decode_cursor` kept in Python; the glue decodes only cursors that re-encode identically and hands the rest to Python |
| `api/v1/upload.py` | `rust/upload-rs` | **done + wired** (`POST /api/v1/upload/direct`: name gate, quotas with the advisory lock, cleanup intent, presigned PUT; proven end to end: Rust begin -> PUT to the Rust-signed URL accepted by MinIO -> Python finalize 200): gate passed (539 recorded, 168 held-out) | `sanitised_upload_name`, `named_as_read`; `checked_upload` kept (geometry content check) |
| `persistence/repositories/tenant_scope.py` | `rust/tenant-scope-rs` | **done + wired**: gate passed (499 recorded, 157 held-out; Python `uuid.UUID` spellings incl. `+`, `_`, `urn:`, braces); answers `GET /api/v1/organization`, `GET`/`PUT /api/v1/organization/repair-settings`, `POST /api/v1/ws/ticket` and `/ws/chat-ticket` (check_websocket.py: Python's sockets take the Rust tickets and refuse each on the other stream), `PUT /api/v1/organization/meshing-standard` with no words (clearing, or Triangles kept with no reading; words go to Python, whose save reads them with the builder model), `POST /api/v1/account/erasure` (`units/account_erasure.rs`; check_erasure.sh compares every table it touches), `GET /api/v1/account/export` (every exported table's columns generated from the models by `rust/tools/gen_export_columns.py`), `GET /api/v1/organization/meshing-standard` (a standard that was read and has words needs `MS.understood`: sent to Python, decided before counting), `POST /auth/session` (`units/auth_session.rs`: the `MESH_API_KEY` gate, the Identity Platform token in `units/firebase_token.rs` as google-auth verifies it here (python-rsa RS256; ES256, other digests, out-of-range signatures and certificates this strict DER reading does not hold are Python's), `account_service.resolve_or_provision` with linking, `LinkRefused`, `SignupDisabled` and the signup grant in one transaction, the audit lines after the commit; check_auth.sh SAME) (Rust-issued tickets open Python's WebSocket: check_websocket.py SAME) | `scope` kept in Python (a SQLAlchemy clause); glue writes the WHERE in SQL |
| `agents/intake/consent.py` | `rust/consent-rs` | **done** (2026-12-20): gate passed, 1762/1762 recorded, held-out match | The intake's first unit. `str.casefold`, `re.IGNORECASE` (CPython's `_sre` lower/cased rules, `re._casefix`) and `str.strip` as 3.12 applies them: check_consent_text.sh compares every code point. Review (fresh agent, 100k fuzzed inputs, 0 differences): left at the boundary are a lone surrogate in the message (the bindings refuse it; the front door leaves such bodies to Python), non-str messages and `named` shapes no caller passes (sets, generators, `$`-keyed dicts: refused with a TypeError), and equal-length overlapping names, which Python orders by hash seed and the port by code point (no engine names overlap) |
| `agents/intake/garbled.py` | `rust/garbled-rs` | **done** (2026-12-20): gate passed, 595/595 recorded, held-out match | `flaw_parts` (a plain-data adapter `flaw` now wraps; `Flaw` and `flaw` stay Python). `\s` and `\b` matched by hand as Python's `re` does on a str; the ASCII-only patterns through the `regex` crate; check_garbled_text.sh puts every code point where only those classes decide (2224128 texts agree) |
| `agents/intake/vocabulary.py` | `rust/vocabulary-rs` | **done** (2026-12-21): gate passed, 3518/3518 recorded, held-out match; size 450 of 458 | Built on display-names-rs (now exposing its tables in the module's order, with `MESH_ENGINE_ALIASES`), registry-rs and purposes-rs, all gated. `str()`/`repr()` of a tool call's values, `str.lower`/`isalnum`/`\w`/`\s` as CPython 3.12 applies them. Re-recorded on 2026-12-21 because `settings/inventory.py` changed: registry-rs, capability-rs, final-result-rs, quality-criteria-rs (all match, all gated again) |
| `agents/intake/refusal.py` | `rust/refusal-rs` | **done** (2026-12-21): gate passed, 429/429 recorded, held-out match | `check` (on vocabulary-rs, gated; `str_or_empty` made public there for it). `Refusal` and `settle` stay Python (a dataclass) |
| `agents/intake/measured_setup.py` | `rust/measured-setup-rs` | **done** (2026-12-21): gate passed, 1128/1128 recorded, held-out match; size 327 of 335 | On ground-plane-rs and vocabulary-rs (gated; ground-plane-rs shares `type_name`, `dict`, `digit`). Python's `float()` of any value, `max()` with NaN and the `:g`/`.3g` formats; the messages in Python's own pieces (`concat!`). Its literals check passed with patch 0016 (2 values excused in gated dependencies) |
| `adapters/object_storage/goog4.py` | `rust/goog4-rs` | **parked** (2026-12-20, ADR-014): 255/255 recorded and held-out 50 + 50 match, every gate check passes but `size`: 271 lines at default formatting vs 143 (8.7x) for a 31-line function. hmac-sha256, hex and percent-encoding replace the hand-written hashing and `quote`; unicode-general-category =0.6.0 (Unicode 15.0) gives `repr`'s escapes, checked against CPython 3.12 on every code point; glibc `%Y` and the 110 letters only newer Unicode case-maps are kept as Python 3.12 does. A 134-line pass came only from a crate `rustfmt.toml` (width 120, compressed parameters) no other crate has; it was removed as a way round the size check | `record` cannot pass a real datetime (the `--inputs` `$datetime` marker reaches the original as a dict), so every recorded case raises and the signing is checked by three Python-computed signatures in the Rust test (GOOG4, AWS4, and year 999 + a letter cased only after Unicode 15.0 + a final sigma). Fresh review fixed: `repr` for every non-printable class (recorded), glibc's unpadded `%Y` below year 1000, Python 3.12's case tables for `lower()`/`upper()` (the 110 letters Rust 1.97's Unicode 17 maps and 15.0 does not are kept). **Left (generated bindings, not the port):** the Python bindings refuse a real `datetime` (`pyconv::from_py` has no datetime branch: `TypeError: unsupported argument type datetime`), so the unit is for Rust callers (`rust/app` storage) only; lone-surrogate `str` arguments, `payload_hash=None` and non-mapping/marker `headers` are converted or refused before the port sees them |
| `application/billing_service.py` | `rust/billing-service-rs` | **done + wired**: gate passed (`unsubscribed`); answers `GET /api/v1/billing/plans`, `GET /api/v1/billing`, `GET /api/v1/admin/ops/jobs/{id}/run-log` (Redis run log, `units/admin_run_log.rs`), `GET /api/v1/admin/ops/jobs/{id}/why`, `GET /api/v1/admin/ops/jobs/{id}/repair-trace` (report and transcript from the store, `units/admin_repair_trace.rs`), `GET /api/v1/admin/ops/activity`, `GET /api/v1/admin/ops/organizations[/{id}]`, `POST .../credit-grants` (idempotent on the operation id), `POST .../manual-plan`, `GET /api/v1/admin/billing/{organizations,plans,usage,organizations/{id},organizations/{id}/ledger}` (admin routes have no pure logic to gate and share this unit's domain; its kill switch sends billing and admin back together); the Stripe family: `POST /api/v1/billing/{checkout,credits/checkout,plan,portal}`, `POST /api/v1/webhooks/stripe`, `GET`/`POST /api/v1/admin/billing/organizations/{id}/invoices`, `POST /api/v1/admin/billing/meter/sweep` (`units/billing_stripe.rs` over the gateway in `units/stripe_gateway.rs`: Stripe's REST API with reqwest, the SDK's form encoding and idempotency keys, `construct_event`'s signature check; check_stripe.sh against a fake Stripe SAME for answers, rows and the requests Stripe received) | `has_live_subscription` kept (reads an ORM row); webhook bodies whose parse this port does not model (non-ASCII signature header, a body serde_json refuses, integers past 18 digits, a coerced SDK field it would refuse, a non-mapping payload object) are proxied; pydantic 422s are answered by `validation.rs` |
| `application/version_service.py` | `rust/version-service-rs` | **done + wired** (17 functions; ported by a helper; re-bridged with the probe readers kept, gate passed: 3135/3135, held-out 387 + 541). Glue `units/version_service.rs` answers `GET /api/v1/parts/{sid}/versions`, `GET /api/v1/versions/{version_id}[/diff,/bundle]`, `DELETE /api/v1/versions/{version_id}` | `probed_plan`, `count_test` kept (read the count probe `use_count_probe` installs; `celery.py` installs it and the API imports `celery.py` under `PIPELINE_BACKEND=celery`); the async store functions stay; `DELETE /api/v1/versions/{id}` in Rust too (soft delete, then the build's label through the ledger; check_ledger_sync.sh SAME) |
| `persistence/repair_job_state.py` | `rust/repair-job-state-rs` | **done + wired**: gate passed (476 recorded); glue `units/repair_job_state.rs` answers `GET /api/v1/admin/repair/queue`, `GET /api/v1/admin/repair/throughput`, `GET /api/v1/admin/repair/jobs/{id}` (advice from `triage-rs`), `POST .../jobs/{id}/assign` and `/decide` (the claim, release and compare-and-set transition as `RepairJobRepository` writes them; check_repair_writes.sh compares the rows) and `/standalone` (its refusals; with `CAD_REPAIR_STANDALONE_JOBS=live` the re-dispatch is proxied) | `pipeline_run.dispatch` stays in Python (the standalone re-run) |
| `application/final_result.py` | `rust/final-result-rs` | **done**: gate passed (2162 recorded, held-out 37; ported by a helper, gate re-run here); `render_message_dict` (the stored record's closing message), `review_outcome_of`, `review_concerns_of`, `review_notes_of`, `asks_of`, and `engineering_text.plain` as a public module; its `ran` list (patch 0011) names the 82 modules the rendering reads | the 59 other exports kept until a ported route calls them; a fresh review of the render path found only hand-edited-record differences, each fixed with a recorded case (2201 recorded); py-compat now recognises only the bridge's marker names |
| `application/delivery_manifest.py` | `rust/delivery-manifest-rs` | **done**: gate passed (295 recorded, held-out 48 + 50); `build_from_entries` (the pure half of `build`, split out in Python) and `evidence_gaps`, for the job status read | `build` kept (reads ORM rows into entries) |
| `application/change_request.py` | `rust/change-request-rs` | **done**: gate passed (229 recorded, held-out 15 + 50); `changed_from` (RESULT-8), for the job status read | the rest kept in Python until a ported route calls it |
| `pipeline/repair_goal.py` | `rust/repair-goal-rs` | **done**: gate passed (47 recorded); `choice_of`, for the job status read's repair section | the rest kept in Python |
| `contracts/decision_record.py` | `rust/decision-record-rs` | **done + wired**: gate passed (224 recorded, held-out 32); `sentences` (with Python's `str.capitalize`), used by `GET /api/v1/admin/ops/jobs/{id}/why` (glue `units/admin_why.rs`) | the 24 other exports kept in Python until a ported route calls them |
| `cad/repair/triage.py` | `rust/triage-rs` | **done**: gate passed (646 recorded, held-out 49 + 50); `recommend_dict` (the admin screen's advice; `recommend` now takes its two switches, read from the settings when not given) | `split`, `recommend`, `defect_from_entity` kept (return dataclasses) |
| `render/mesh_report.py` | `rust/mesh-report-rs` | **done + wired**: gate passed (287 recorded); `mesh_report_html`, served at `/report.html` | |
| `render/vtk_export.py` | `rust/vtk-export-rs` | **done + wired**: gate passed (88 recorded, coverage 100%) after patch 0013 (`binascii.Error` raised as itself); `surface_to_vtk`, served at `/surface.vtk` | |
| `render/signoff_report.py` | `rust/signoff-report-rs` | **done + wired**: gate passed (305 recorded); `with_check`, served at `/signoff.html` | |
| `contracts/repair_plain.py` | `rust/repair-plain-rs` | **done** (ported by a helper, gate re-run here): 589 recorded, held-out 17 + 50; `leaks`, `type_key`, `type_words`, `STATUS_WORDS` | `plain`, `a_or_an` kept until a ported route calls them |
| `render/repair_report.py` | `rust/repair-report-rs` | **parked**: 249/249 recorded, held-out 25 + 50; gate fails only `size` (570 vs 347) | Owner decision 4 |
| `application/build_ledger_data.py` | `rust/build-ledger-data-rs` | **parked** (ported by a helper): 1684/1684 recorded, held-out 214 + 250; gate fails only `size` (935 vs 617) | Owner decision 3. Reviewed by a fresh agent; its reachable findings fixed |
| `application/build_ledger_record.py` | `rust/build-ledger-record-rs` | **done + wired** (`GET /api/v1/parts/{sid}/builds`, `GET /api/v1/parts/{sid}/builds/{n}`, `GET /api/v1/parts/{sid}/studies[/{id}]`, `POST .../stop`, the study build picture (`units/studies.rs`; a read of a running study (it reaps) and a stop of a live one are sent to Python, decided before counting by a peek at the study's row); the workspace contract's shapes in `units/contract.rs`; the ledger sync with its writes, `to_build`, the Build dump, the study-view backfill; check_ledger_sync.sh SAME for inserts, study points and the queued view): gate passed (1739 recorded, held-out 171 + 218; ported by a helper, gate re-run here) | `number_new` kept (`list(range(...))` exhausts memory on the counts its type allows); narration.STAGES copied with `// recorded-literal:` marks |
| `engines/ground_plane.py` | `rust/ground-plane-rs` | **done** (2026-12-21): gate passed, 247/247 recorded | `floor_of`, `up_word`, `is_ground`, `ground_patch_name`, `body_walls`, `manifest_is_grounded`. Kept in Python: `to_up_frame`/`from_up_frame` (numpy arrays: the geometry stays Python, ADR-001), `ground_rule` (a class), `is_ground_word` (contracts/patch_names, not ported yet) |
| `engines/registry.py` | `rust/registry-rs` | **done**: gate passed (2535 recorded, held-out 176 + 300; size 326 of 329, `display-names-rs` gated and not counted) | ADR-012 part 1. The catalogue (`ENGINE_CATALOG`, the word tables it reads) is generated into `src/port/tables.rs` by `rust/tools/gen_engine_specs.py`; rerun it when an engine spec changes. `get_spec`, `spec_or_default` kept (return an `EngineSpec`). `resolve_engine_params`' warning log line is the caller's to write. `given` is JSON plus `$int`/`$num`/`$object`; a lone-surrogate str (`$utf16`, or a `$dict` with such a key) is not handled (serde_json refuses one on the Rust side). Fresh review: `$object` dicts and -0.0 fixed with cases; open: Rust std's case mapping is newer Unicode than Python 3.12's 15.0 (`ƛ`, `ɤ`, Garay upper/lower differ; every port shares this), tests that monkeypatch `ENGINE_CATALOG` see the Python catalogue only |
| `engines/purposes.py` | `rust/purposes-rs` | **done**: gate passed (2116 recorded, held-out 137 + 300; size 336 of 449) | `PURPOSES` generated by `rust/tools/gen_engine_specs.py`. `Purpose`, `get_purpose`, `is_compatible`, `serving_capabilities`, `engines_producing_topology` (the registry's is ported), `compatible_purposes` kept (an `EngineSpec` or a `Purpose` crosses). Fresh review: `$utf16`/`$codepoints` strs, `$dict` and `$bytes` values now read as Python does (recorded). Left: a `frozenset` crosses as a set (refused as unhashable where Python raises `KeyError`), object instances and non-container iterables (`dict_keys`, generators) are refused by the generated bindings, the bindings take only `str` for the label and topology functions (Python's `str(key or "")` also takes `None`) |
| `engines/capability.py` | `rust/capability-rs` | **done**: gate passed (3052 recorded, held-out 268 + 400; size 771 of 887) | Catalogue, word tables and purpose flow kinds generated by `rust/tools/gen_engine_specs.py`. `geometry_form`, `geometry_form_of_state` kept (read the STEP file on disk for FORMATS' faceted census); `accepts`, `designed_for`, `covers_passages`, `refusal`, `takes_line`, `delivers_line` kept (take one `EngineSpec`). A `specs` mapping cannot carry an `EngineSpec`, so the port gives Python's errors for what such a mapping holds (`dict()` and 3.12's short-list `sorted` emulated). Fresh review: `engines_covering` now takes any iterable (fitness.py passes `dict.fromkeys`) and any `passages` value, bytes/NaN keys and set ordering fixed, all recorded. Left (generated bindings): `str`/`bool`/list-only parameters refuse what Python's truthiness accepts (`None`, sets, generators), `specs` is converted before Python would read it, object instances and enums cross as their data (an `EngineSpec`-holding `specs`, as tests/unit/engines/test_engine_capability_matrix.py:360 passes, stays a Python-only path); a numpy int `passages` may cross as an int |
| `engines/preflight.py` | none | **not a unit**: no export is pure (`check_domain`, `read_refusal` return a `PreflightRefusal` dataclass, `zero_face_feedback` reads the workspace's polyMesh and returns a `GateFeedback`, `clear_refusal` deletes a file) | Its policy lives in `engines/domain_extent_gate.evaluate_domain_extents`, the candidate to bridge instead |
| `engines/determinism.py` | `rust/determinism-rs` | **done**: gate passed (238 recorded; held-out found nothing new to try; size 266 of 1490) | Only `comparable` (Python `==` over two stamps: exact int/float, NaN identity inside containers, paths and instances as objects). Everything else reads the environment at import (`MESH_*`), the cgroup quota, the workspace or the process's run record and is kept. Fresh review: instances and `$path` fixed with cases; left: dataclass instances with field `__eq__` are taken as unequal, distinct NaN objects inside containers are taken as identical, values the bindings cannot convert (`Decimal`, enums) raise before Python would read them |
| `engines/domain_extent_gate.py` | `rust/domain-extent-gate-rs` | **done**: gate passed (1355 recorded, held-out 108 + 200; size 779 of 1010 with `py-re`; one `// recorded-literal:` for strerror(ERANGE)) | `manifest_symmetry_faces`, `parse_requested_extents` (Python `re` via py-re + fancy-regex, no backtracking limit), `check_domain_extents`, `far_field_exists`, `extent_gate_for_request`; Python `float()`, `.3g`/`.4g`, `int(float)` re-implemented. `evaluate_domain_extents` (preflight's verdict) kept: it returns an `ExtentVerdict`. Fresh review: long request texts (fancy-regex's backtrack limit dropped the match), `float ** 2` overflow and bytes values fixed with cases. Left: regex-syntax and Rust std carry Unicode 16 tables (Python 3.12: 15.0), so digits/letters new in 16 (Garay, Todhri, ...) match `\d`/`\w` here; values the bindings cannot convert (`Decimal`, numpy scalars) raise before Python would read them |
| `engines/quality_criteria.py` | `rust/quality-criteria-rs` | **done**: gate passed (1310 recorded, held-out 95 + 200; size 549 of 572) | `evaluate`, `production_grade`, `measurements_from_manifest` (3.12's compensated float `sum()`), `render_report`, `render_defaults_block`; each engine's `criteria` generated by `rust/tools/gen_engine_specs.py`. `criteria_for`, `gate_declared_criteria` (a `GateFeedback` str carrying cause and facts), `human_feedback_axis`, `compose_review_rubric`, `render_review_rubric` kept. Value domain: JSON as manifests hold it (+ `$int`/`$num`/`$object`); tuples, sets, bytes and non-str keys are outside it (every producer builds lists). Fresh review: -0.0 == 0, exact int/float ordering and compensated sums fixed with cases. Left: ints past 128 bits, `engine=None`, non-bool `include_advisory` (bindings). **Found by the review: recordings run on the venv's Python 3.12.14, production's Dockerfile pins 3.11.17** (`sum()` of floats and Unicode tables differ between them) |
| `engines/bucket_files.py` | `rust/bucket-files-rs` | **done**: gate passed (269 recorded, held-out 50 + 50) | Only `object_key` (an f-string; any value, a lone-surrogate name or a path included). `keepable`, `packable`, `pack`, `write_stand_ins`, `present`, `size`, `fetch` kept (workspace or bucket I/O); the rest are classes, generators or take callables. Fresh review: the surrogate/non-str inputs fixed with cases; `crc32_combine` is pure but not exported (not in `__all__`), so the bridge did not offer it |
| `engines/fitness.py` | `rust/fitness-rs` | **done**: gate passed (825 recorded, held-out 90 + 200) | `wilson_lower`, `wilson_upper` (Python's correctly rounded int/int division, via num-bigint), `class_levels` (Python iteration and unpacking errors), `ranked_engines`. Kept: everything taking `ShapeTraits`, `EngineFit` or `Evidence` (`shape_class`, `shape_words`, `facts_of`, `fit_words`, `evidence_words`, `validity_step`, ... - pure over dataclass fields, candidates once a dataclass crosses as data), `brief_facts` (engine_fallback.layer_request), `flow_ranking` and `recommend` (the committed table), the classes. Fresh review: no port difference; tuples (what engine_fallback passes) added as cases; left: the bindings take only i64/str/list where Python takes any int, iterable or str |

ADR-012 part 1's listed modules are all taken (2026-12-20): registry, purposes, capability, determinism, domain_extent_gate,
quality_criteria, bucket_files, fitness gated; preflight has no pure export. The pure functions over dataclass arguments
(fitness' `ShapeTraits`/`Evidence` readers, `evaluate_domain_extents`, `check_domain`) wait on a way to pass a dataclass as data.
Each shared Python-value helper (repr, `==`, iteration, `dict()`, `float()`) is copied per crate today.

Next leaves to take: the remaining pure `contracts/` files (`engine_text`,
`one_click`, `shell_thickness`, `geometry_units`: needs py-compat, waits on decision 1), then `redis_keys.py` with `settings`.
Shared Python-semantics helpers (whitespace, IGNORECASE classes, mapping markers) repeat per crate
for now; fold them into one crate at the lift.

## Tool issues (rust-anything 6.3.0)

- `gate` literals check did not join Python implicit string concatenation. **Fixed locally**: `rust/tools/rust-anything-patches/0001-*` (tested, reviewed); gate `errors-rs` with the patched binary.
- Generated bindings answered wrong calls to keyword-only functions with PyO3's wording. **Fixed locally** in patches 0002/0003 (reviewed).
- `app replay` compares numbers by value (`1e-05` equals `0.00001`), so float TEXT differences pass it; FastAPI writes floats two ways (pydantic-core for annotated routes, json.dumps otherwise). Checked by rust/tools/check_raw_bodies.py.
- `app record` replays each case with only the earlier cases on the SAME path, so an effect across paths (a version delete relabelling a build) is not observed by a later GET; such effects get a check script (check_ledger_sync.sh).
- `bridge` kept a Python function that writes a module global (`global x`) but bridged the functions that read it, so `probed_plan`/`count_test` were ported as if no probe were ever installed. Kept by hand with `--keep`; **fixed locally** in patch 0007 (readers of a `global`-rebound name are kept).
- The generated router's per-path method fallback made axum add `Allow: GET,HEAD` to answers the original gave for a method no unit took (a DELETE on a path Rust answers GET for). **Fixed locally** in patch 0008: one `any` handler per path dispatches by method.
- `gate`'s literals check scans a path dependency's generated binding files (`js.rs`) as if they were port code: a gated unit
  depending on purposes-rs failed on `9007199254740992.0` in `purposes-rs/src/js.rs`. capability-rs generates the purpose flow
  kinds it needs instead of depending on purposes-rs. Not patched.

## Owner decisions waiting

1. **Shared helper crate and the size check.** `rust/py-compat` holds Python built-in semantics every unit needs.
   The gate's `size` check counts a path dependency's lines as part of each unit (3x the Python + 50), so a small
   unit that uses it fails (`body_names`: 217 port lines + 449 shared, limit 227). Options: a standing `[[size]]`
   allowance for `py-compat` (recommended), or copy only the needed helpers into each unit.
   Tried 2026-12-20 under ADR-014 (no allowance): `body_names` calls `str()` on any value (`readable(name: object)`,
   `str(r["id"])`), so it needs `repr` of lists, dicts, floats and strs (Python's printable table) plus truthiness, type
   names and mapping reads. A self-contained port (only those helpers copied in, the `regex` crate with the three patterns
   written in Python `re` terms instead of `py-re` + fancy-regex, the dead `[A-Za-z]{0,2}[\d\W_]+` test dropped, and even
   narrowed to JSON values with Python-only values refused) is 304 lines against
   227: about 150 lines of Python built-ins for a 59-line module. A split does not help: every seam (`readable`/`is_id_said`,
   `of_rows`/`of_spec`) needs the same `str()`. Stays in Python unless the owner allows the helper.
2. **`goog4.sign` size.** 271 lines at default formatting against 143; most of it is Python `repr` for the KeyError
   text and the case and escape tables that keep it equal to 3.12. Stays in Python (ADR-014) unless the owner allows
   it.
3. **`build_ledger_data` size.** The plot-data module (189 counted lines) leans on Python built-ins with no Rust
   equivalent: `int()`/`float()` parsing, `repr`, `.3g`/`,` formatting, 3.12's `sum()`, `str.capitalize`, NaN-aware
   `list.sort`, exact TypeError text. Every recorded case matches (1684/1684, held-out 214 + 250) and every other
   check passes; the port is 935 lines against a 617-line budget (4.9x). A `[[size]]` entry for
   `src/meshpipeline/application/build_ledger_data.py` (max 5) would let it pass. Until then it is parked and the
   builds routes that need it (outputs, fields, series, spreads, histogram) stay in Python.
   Tried 2026-12-20: about 470 of the 935 lines are Python built-ins over arbitrary values (int()/float() parsing, hashing
   for the sets, `==` and ordering across int/float/bool, `repr`, format specs, 3.12 `sum()`, NaN-aware sort). The module's own seams (fields, series, histogram, outputs) were costed: `outputs`
   (~20 lines of Rust for a 12-line function) and perhaps `fields` would pass alone, but `series` needs nearly all of those
   built-ins (~650 lines against ~290) and `histogram` most of them (~330 against ~180), so the routes that matter stay in
   Python either way. A split for `outputs`/`fields` only is possible later as its own change.
4. **`repair_report` size.** The 99-line page renderer (`render/repair_report.py`) applies `str()`, `float()`,
   `.3g`/`+.2f`/`.0f` formatting and truthiness to whatever JSON the stored section holds. Every recorded case
   matches (249/249, held-out 25 + 50); the port is 570 lines (486 port + 84 `py-re` through `repair-plain-rs`)
   against a 347-line budget (5.8x). Its regex guard was split out as `repair-plain-rs`, which passes its own gate.
   The tool's Python type table has no TypedDict, so the section's real (typed) domain cannot be declared to shrink
   it. A `[[size]]` entry for `src/meshpipeline/render/repair_report.py` (max 6) would let it pass; until then
   `/repair/report.html` stays in Python.
   Tried 2026-12-20: of the 486 port lines about 250 are Python built-ins (`float()` of strings with Unicode digits and
   `_`, `str()`/`repr`, `.3g`/`+.2f`/`.0f`, truthiness, iteration), 93 `key_rows`, 95 the page. `py-re`'s 84 lines could
   leave the count if `repair-plain-rs` copied the few lines of it it uses, but 486 alone is over 347, and a split along
   `key_rows` gives a piece needing ~310 lines against ~176. Stays in
   Python.

5. **Which Python is the reference.** Production runs CPython 3.11.17 (Dockerfile `PYTHON_VERSION`); every
   recording was made with the repo venv's 3.12.14, so the Rust port reproduces 3.12 where the two differ: float
   `sum()` (3.12 compensates its rounding), the Unicode tables behind `str.isdigit`/`\w`/case mapping, and some
   error texts. Options: (a) move production to 3.12 (the venv already runs it; `requires-python = ">=3.11"`), or
   (b) make a 3.11.17 venv the reference and record and gate every unit and the app again under it. Until then the
   reference is 3.12.

## Open questions

- Personal dev slug for this task (ADR-005).

## Out of scope

- Frontend: `apps/`, `ui/`, `packages/`.
- Geometry core `cad/`, `engines/` (ADR-001), until a later ADR.
- Security audit (after the port, ADR-007).
