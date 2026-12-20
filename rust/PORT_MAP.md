# Port map: hexera-platform

39 of 59 units have a Rust port; no original changed since it was recorded.

| Stage | Done | Progress |
| --- | ---: | --- |
| Ported | 39 of 59 units | `█████████████░░░░░░░` 66% |
| Recorded | 39 of 39 ports | `████████████████████` 100% |
| Matching the original | 38 of 39 ports | `███████████████████░` 97% |
| Gate passed | 35 of 39 ports | `██████████████████░░` 90% |
| Switched on | 0 of 39 ports | `░░░░░░░░░░░░░░░░░░░░` 0% |

**Next:** `src/meshpipeline/application/build_ledger_data.py` (gate failed): fix `size`, then run `rust-anything gate rust/build-ledger-data-rs`. 38 more ports have a next step in the table below.

## Ports

| Unit | Crate | Status | Cases | Last diff | Last gate | Next step |
| --- | --- | --- | ---: | ---: | --- | --- |
| [`src/meshpipeline/adapters/object_storage/goog4.py`](../src/meshpipeline/adapters/object_storage/goog4.py) | [`rust/goog4-rs`](../rust/goog4-rs) | recorded | 234 | 234/234 (previous port) | failed (previous port) | diff it with `rust-anything diff rust/goog4-rs` |
| [`src/meshpipeline/api/pagination.py`](../src/meshpipeline/api/pagination.py) | [`rust/pagination-rs`](../rust/pagination-rs) | gate passed | 132 | 132/132 | passed | switch it on with `rust-anything enable rust/pagination-rs` |
| [`src/meshpipeline/api/v1/upload.py`](../src/meshpipeline/api/v1/upload.py) | [`rust/upload-rs`](../rust/upload-rs) | gate passed | 539 | 539/539 | passed | switch it on with `rust-anything enable rust/upload-rs` |
| [`src/meshpipeline/application/billing_service.py`](../src/meshpipeline/application/billing_service.py) | [`rust/billing-service-rs`](../rust/billing-service-rs) | gate passed | 1 | 1/1 | passed | switch it on with `rust-anything enable rust/billing-service-rs` |
| [`src/meshpipeline/application/build_ledger_data.py`](../src/meshpipeline/application/build_ledger_data.py) | [`rust/build-ledger-data-rs`](../rust/build-ledger-data-rs) | gate failed | 1684 | 1684/1684 | failed | fix `size`, then run `rust-anything gate rust/build-ledger-data-rs` |
| [`src/meshpipeline/application/build_ledger_record.py`](../src/meshpipeline/application/build_ledger_record.py) | [`rust/build-ledger-record-rs`](../rust/build-ledger-record-rs) | gate passed | 1739 | 1739/1739 | passed | switch it on with `rust-anything enable rust/build-ledger-record-rs` |
| [`src/meshpipeline/application/change_request.py`](../src/meshpipeline/application/change_request.py) | [`rust/change-request-rs`](../rust/change-request-rs) | gate passed | 229 | 229/229 | passed | switch it on with `rust-anything enable rust/change-request-rs` |
| [`src/meshpipeline/application/delivery_manifest.py`](../src/meshpipeline/application/delivery_manifest.py) | [`rust/delivery-manifest-rs`](../rust/delivery-manifest-rs) | gate passed | 295 | 295/295 | passed | switch it on with `rust-anything enable rust/delivery-manifest-rs` |
| [`src/meshpipeline/application/final_result.py`](../src/meshpipeline/application/final_result.py) | [`rust/final-result-rs`](../rust/final-result-rs) | gate passed | 2201 | 2201/2201 | passed | switch it on with `rust-anything enable rust/final-result-rs` |
| [`src/meshpipeline/application/projects.py`](../src/meshpipeline/application/projects.py) | [`rust/projects-rs`](../rust/projects-rs) | gate passed | 583 | 583/583 | passed | switch it on with `rust-anything enable rust/projects-rs` |
| [`src/meshpipeline/application/version_service.py`](../src/meshpipeline/application/version_service.py) | [`rust/version-service-rs`](../rust/version-service-rs) | gate passed | 3135 | 3135/3135 | passed | switch it on with `rust-anything enable rust/version-service-rs` |
| [`src/meshpipeline/artifact_keys.py`](../src/meshpipeline/artifact_keys.py) | [`rust/artifact-keys-rs`](../rust/artifact-keys-rs) | gate passed | 4688 | 4688/4688 | passed | switch it on with `rust-anything enable rust/artifact-keys-rs` |
| [`src/meshpipeline/cad/repair/triage.py`](../src/meshpipeline/cad/repair/triage.py) | [`rust/triage-rs`](../rust/triage-rs) | gate passed | 646 | 646/646 | passed | switch it on with `rust-anything enable rust/triage-rs` |
| [`src/meshpipeline/contracts/api_key.py`](../src/meshpipeline/contracts/api_key.py) | [`rust/api-key-rs`](../rust/api-key-rs) | gate passed | 515 | 515/515 | passed | switch it on with `rust-anything enable rust/api-key-rs` |
| [`src/meshpipeline/contracts/body_names.py`](../src/meshpipeline/contracts/body_names.py) | [`rust/body-names-rs`](../rust/body-names-rs) | gate failed | 1444 | 1444/1444 | failed | fix `size`, then run `rust-anything gate rust/body-names-rs` |
| [`src/meshpipeline/contracts/decision_record.py`](../src/meshpipeline/contracts/decision_record.py) | [`rust/decision-record-rs`](../rust/decision-record-rs) | gate passed | 224 | 224/224 | passed | switch it on with `rust-anything enable rust/decision-record-rs` |
| [`src/meshpipeline/contracts/display_names.py`](../src/meshpipeline/contracts/display_names.py) | [`rust/display-names-rs`](../rust/display-names-rs) | gate passed | 565 | 565/565 | passed | switch it on with `rust-anything enable rust/display-names-rs` |
| [`src/meshpipeline/contracts/element_words.py`](../src/meshpipeline/contracts/element_words.py) | [`rust/element-words-rs`](../rust/element-words-rs) | gate passed | 296 | 296/296 | passed | switch it on with `rust-anything enable rust/element-words-rs` |
| [`src/meshpipeline/contracts/intake_formats.py`](../src/meshpipeline/contracts/intake_formats.py) | [`rust/intake-formats-rs`](../rust/intake-formats-rs) | gate passed | 1345 | 1345/1345 | passed | switch it on with `rust-anything enable rust/intake-formats-rs` |
| [`src/meshpipeline/contracts/mesh_purpose.py`](../src/meshpipeline/contracts/mesh_purpose.py) | [`rust/mesh-purpose-rs`](../rust/mesh-purpose-rs) | gate passed | 36 | 36/36 | passed | switch it on with `rust-anything enable rust/mesh-purpose-rs` |
| [`src/meshpipeline/contracts/repair_plain.py`](../src/meshpipeline/contracts/repair_plain.py) | [`rust/repair-plain-rs`](../rust/repair-plain-rs) | gate passed | 589 | 589/589 | passed | switch it on with `rust-anything enable rust/repair-plain-rs` |
| [`src/meshpipeline/contracts/review_outcome.py`](../src/meshpipeline/contracts/review_outcome.py) | [`rust/review-outcome-rs`](../rust/review-outcome-rs) | gate passed | 227 | 227/227 | passed | switch it on with `rust-anything enable rust/review-outcome-rs` |
| [`src/meshpipeline/contracts/true_size.py`](../src/meshpipeline/contracts/true_size.py) | [`rust/true-size-rs`](../rust/true-size-rs) | gate passed | 91 | 91/91 | passed | switch it on with `rust-anything enable rust/true-size-rs` |
| [`src/meshpipeline/engines/bucket_files.py`](../src/meshpipeline/engines/bucket_files.py) | [`rust/bucket-files-rs`](../rust/bucket-files-rs) | gate passed | 269 | 269/269 | passed | switch it on with `rust-anything enable rust/bucket-files-rs` |
| [`src/meshpipeline/engines/capability.py`](../src/meshpipeline/engines/capability.py) | [`rust/capability-rs`](../rust/capability-rs) | gate passed | 3052 | 3052/3052 | passed | switch it on with `rust-anything enable rust/capability-rs` |
| [`src/meshpipeline/engines/determinism.py`](../src/meshpipeline/engines/determinism.py) | [`rust/determinism-rs`](../rust/determinism-rs) | gate passed | 238 | 238/238 | passed | switch it on with `rust-anything enable rust/determinism-rs` |
| [`src/meshpipeline/engines/domain_extent_gate.py`](../src/meshpipeline/engines/domain_extent_gate.py) | [`rust/domain-extent-gate-rs`](../rust/domain-extent-gate-rs) | gate passed | 1355 | 1355/1355 | passed | switch it on with `rust-anything enable rust/domain-extent-gate-rs` |
| [`src/meshpipeline/engines/fitness.py`](../src/meshpipeline/engines/fitness.py) | [`rust/fitness-rs`](../rust/fitness-rs) | gate passed | 825 | 825/825 | passed | switch it on with `rust-anything enable rust/fitness-rs` |
| [`src/meshpipeline/engines/purposes.py`](../src/meshpipeline/engines/purposes.py) | [`rust/purposes-rs`](../rust/purposes-rs) | gate passed | 2116 | 2116/2116 | passed | switch it on with `rust-anything enable rust/purposes-rs` |
| [`src/meshpipeline/engines/quality_criteria.py`](../src/meshpipeline/engines/quality_criteria.py) | [`rust/quality-criteria-rs`](../rust/quality-criteria-rs) | gate passed | 1310 | 1310/1310 | passed | switch it on with `rust-anything enable rust/quality-criteria-rs` |
| [`src/meshpipeline/engines/registry.py`](../src/meshpipeline/engines/registry.py) | [`rust/registry-rs`](../rust/registry-rs) | gate passed | 2535 | 2535/2535 | passed | switch it on with `rust-anything enable rust/registry-rs` |
| [`src/meshpipeline/errors.py`](../src/meshpipeline/errors.py) | [`rust/errors-rs`](../rust/errors-rs) | gate passed | 390 | 390/390 | passed | switch it on with `rust-anything enable rust/errors-rs` |
| [`src/meshpipeline/persistence/repair_job_state.py`](../src/meshpipeline/persistence/repair_job_state.py) | [`rust/repair-job-state-rs`](../rust/repair-job-state-rs) | gate passed | 476 | 476/476 | passed | switch it on with `rust-anything enable rust/repair-job-state-rs` |
| [`src/meshpipeline/persistence/repositories/tenant_scope.py`](../src/meshpipeline/persistence/repositories/tenant_scope.py) | [`rust/tenant-scope-rs`](../rust/tenant-scope-rs) | gate passed | 499 | 499/499 | passed | switch it on with `rust-anything enable rust/tenant-scope-rs` |
| [`src/meshpipeline/pipeline/repair_goal.py`](../src/meshpipeline/pipeline/repair_goal.py) | [`rust/repair-goal-rs`](../rust/repair-goal-rs) | gate passed | 47 | 47/47 | passed | switch it on with `rust-anything enable rust/repair-goal-rs` |
| [`src/meshpipeline/render/mesh_report.py`](../src/meshpipeline/render/mesh_report.py) | [`rust/mesh-report-rs`](../rust/mesh-report-rs) | gate passed | 287 | 287/287 | passed | switch it on with `rust-anything enable rust/mesh-report-rs` |
| [`src/meshpipeline/render/repair_report.py`](../src/meshpipeline/render/repair_report.py) | [`rust/repair-report-rs`](../rust/repair-report-rs) | gate failed | 249 | 249/249 | failed | fix `size`, then run `rust-anything gate rust/repair-report-rs` |
| [`src/meshpipeline/render/signoff_report.py`](../src/meshpipeline/render/signoff_report.py) | [`rust/signoff-report-rs`](../rust/signoff-report-rs) | gate passed | 305 | 305/305 | passed | switch it on with `rust-anything enable rust/signoff-report-rs` |
| [`src/meshpipeline/render/vtk_export.py`](../src/meshpipeline/render/vtk_export.py) | [`rust/vtk-export-rs`](../rust/vtk-export-rs) | gate passed | 88 | 88/88 | passed | switch it on with `rust-anything enable rust/vtk-export-rs` |

## Whole app

| Glue | Runs |
| --- | --- |
| `rust/app/src/units/account_erasure.rs` | Rust only |
| `rust/app/src/units/account_export.rs` | Rust only |
| `rust/app/src/units/admin_repair_trace.rs` | Rust only |
| `rust/app/src/units/admin_run_log.rs` | Rust only |
| `rust/app/src/units/admin_why.rs` | Rust only |
| `rust/app/src/units/api_key.rs` | Rust, handing some cases to the original |
| `rust/app/src/units/auth_session.rs` | Rust, handing some cases to the original |
| `rust/app/src/units/billing_service.rs` | Rust, handing some cases to the original |
| `rust/app/src/units/billing_stripe.rs` | Rust only |
| `rust/app/src/units/build_ledger_record.rs` | Rust only |
| `rust/app/src/units/cancel_read.rs` | Rust only |
| `rust/app/src/units/contract.rs` | Rust only |
| `rust/app/src/units/engine_tables.rs` | Rust only |
| `rust/app/src/units/export_columns.rs` | Rust only |
| `rust/app/src/units/firebase_token.rs` | Rust only |
| `rust/app/src/units/geometry_files.rs` | Rust only |
| `rust/app/src/units/intake_formats.rs` | Rust only |
| `rust/app/src/units/job_status.rs` | Rust only |
| `rust/app/src/units/pagination.rs` | Rust, handing some cases to the original |
| `rust/app/src/units/projects.rs` | Rust, handing some cases to the original |
| `rust/app/src/units/repair_job_state.rs` | Rust only |
| `rust/app/src/units/review_read.rs` | Rust only |
| `rust/app/src/units/stripe_gateway.rs` | Rust only |
| `rust/app/src/units/studies.rs` | Rust only |
| `rust/app/src/units/tenant_scope.rs` | Rust, handing some cases to the original |
| `rust/app/src/units/upload.rs` | Rust, handing some cases to the original |
| `rust/app/src/units/version_service.rs` | Rust only |

## Not ported yet

In the order `analyze` suggests.

| Unit | Status | Lines | Exports | Readiness |
| --- | --- | ---: | ---: | ---: |
| [`tools/demo/`](../tools/demo/) | ready | 178 | 6 | 85 |
| [`devtools/validation/v4_eval/subsets/`](../devtools/validation/v4_eval/subsets/) | ready | 177 | 5 | 73 |
| [`deploy/gcp/worker/`](../deploy/gcp/worker/) | ready | 386 | 17 | 51 |
| [`deploy/`](../deploy/) | blocked | 28 | 0 | 88 |
| [`devtools/fea_reference/`](../devtools/fea_reference/) | caution | 211 | 3 | 70 |
| [`tools/`](../tools/) | ready | 170 | 2 | 74 |
| [`devtools/release/`](../devtools/release/) | ready | 324 | 15 | 74 |
| [`alembic/`](../alembic/) | ready | 54 | 3 | 100 |
| [`src/meshpipeline/adapters/`](../src/meshpipeline/adapters/) | ready | 0 | 0 | 100 |
| [`src/meshpipeline/agent_tools/`](../src/meshpipeline/agent_tools/) | ready | 0 | 0 | 100 |
| [`src/meshpipeline/agents/`](../src/meshpipeline/agents/) | ready | 0 | 0 | 100 |
| [`devtools/validation/v4_eval/snap/`](../devtools/validation/v4_eval/snap/) | caution | 965 | 33 | 16 |
| [`src/meshpipeline/api/v1/workspace/`](../src/meshpipeline/api/v1/workspace/) | blocked | 408 | 15 | 43 |
| [`alembic/versions/`](../alembic/versions/) | caution | 1612 | 64 | 56 |
| [`devtools/fitness/`](../devtools/fitness/) | caution | 697 | 11 | 26 |
| [`devtools/quality/`](../devtools/quality/) | blocked | 2311 | 58 | 0 |
| [`devtools/validation/v4_eval/`](../devtools/validation/v4_eval/) | blocked | 12458 | 420 | 0 |
| [`devtools/validation/`](../devtools/validation/) | blocked | 4551 | 129 | 0 |
| [`devtools/validation/v3_eval/`](../devtools/validation/v3_eval/) | caution | 2987 | 112 | 0 |
| [`devtools/`](../devtools/) | caution | 1857 | 36 | 0 |

5 of these units have no port on purpose (5 blocked, 0 kept in the original), so 15 units are left to port:

- `deploy/`: blocked, Uses dynamic code (eval, code built at runtime or computed imports)
- `src/meshpipeline/api/v1/workspace/`: blocked, `fastapi` has no Rust equivalent; Uses dynamic code (eval, code built at runtime or computed imports)
- `devtools/quality/`: blocked, Uses dynamic code (eval, code built at runtime or computed imports)
- `devtools/validation/v4_eval/`: blocked, Uses dynamic code (eval, code built at runtime or computed imports)
- `devtools/validation/`: blocked, Uses dynamic code (eval, code built at runtime or computed imports)

## Port details

### `src/meshpipeline/adapters/object_storage/goog4.py` in `rust/goog4-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/goog4-rs`
- **Source:** [`src/meshpipeline/adapters/object_storage/goog4.py`](../src/meshpipeline/adapters/object_storage/goog4.py)
- **Crate:** [`rust/goog4-rs`](../rust/goog4-rs), Python (`pyo3`): [`src/port.rs`](../rust/goog4-rs/src/port.rs), [`cases.jsonl`](../rust/goog4-rs/cases.jsonl), [`rust-anything.json`](../rust/goog4-rs/rust-anything.json)
- **Recording:** 234 cases, 89.7 KB
- **Original:** unchanged
- **Last diff:** 234/234 cases match, 2026-12-20 (previous port)
- **Last gate:** failed (`size`), 234/234 cases match, 2026-12-20 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `sign`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/api/pagination.py` in `rust/pagination-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/pagination-rs`
- **Source:** [`src/meshpipeline/api/pagination.py`](../src/meshpipeline/api/pagination.py)
- **Crate:** [`rust/pagination-rs`](../rust/pagination-rs), Python (`pyo3`): [`src/port.rs`](../rust/pagination-rs/src/port.rs), [`cases.jsonl`](../rust/pagination-rs/cases.jsonl), [`rust-anything.json`](../rust/pagination-rs/rust-anything.json)
- **Recording:** 132 cases, 19.3 KB
- **Original:** unchanged
- **Last diff:** 132/132 cases match, 2026-12-20
- **Last gate:** passed, 132/132 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `clamp_limit`, `encode_cursor`
- **Kept in the original:** `decode_cursor`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/credits, GET /api/v1/credits/history, gate SKIPPED, replay 992/992

### `src/meshpipeline/api/v1/upload.py` in `rust/upload-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/upload-rs`
- **Source:** [`src/meshpipeline/api/v1/upload.py`](../src/meshpipeline/api/v1/upload.py)
- **Crate:** [`rust/upload-rs`](../rust/upload-rs), Python (`pyo3`): [`src/port.rs`](../rust/upload-rs/src/port.rs), [`cases.jsonl`](../rust/upload-rs/cases.jsonl), [`rust-anything.json`](../rust/upload-rs/rust-anything.json)
- **Recording:** 539 cases, 63.6 KB
- **Original:** unchanged
- **Last diff:** 539/539 cases match, 2026-12-20
- **Last gate:** passed, 539/539 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `sanitised_upload_name`, `named_as_read`
- **Kept in the original:** `StepFileOut`, `name_gate`, `checked_upload`, `upload_step_file`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to POST /api/v1/upload/direct, gate SKIPPED, replay 992/992

### `src/meshpipeline/application/billing_service.py` in `rust/billing-service-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/billing-service-rs`
- **Source:** [`src/meshpipeline/application/billing_service.py`](../src/meshpipeline/application/billing_service.py)
- **Crate:** [`rust/billing-service-rs`](../rust/billing-service-rs), Python (`pyo3`): [`src/port.rs`](../rust/billing-service-rs/src/port.rs), [`cases.jsonl`](../rust/billing-service-rs/cases.jsonl), [`rust-anything.json`](../rust/billing-service-rs/rust-anything.json)
- **Recording:** 1 case, 164 bytes
- **Original:** unchanged
- **Last diff:** 1/1 case matches, 2026-12-20
- **Last gate:** passed, 1/1 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `unsubscribed`
- **Kept in the original:** `NotSubscribed`, `AlreadySubscribed`, `start_checkout`, `start_credit_checkout`, `change_plan`, `has_live_subscription`, `portal_url`, `read_subscription`, `handle_event`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/billing, GET /api/v1/billing/plans, GET /api/v1/admin/ops/activity, GET /api/v1/admin/ops/organizations, GET /api/v1/admin/ops/organizations/{organization_id}, POST /api/v1/admin/ops/organizations/{organization_id}/credit-grants, POST /api/v1/admin/ops/organizations/{organization_id}/manual-plan, GET /api/v1/admin/billing/organizations, GET /api/v1/admin/billing/organizations/{organization_id}, GET /api/v1/admin/billing/plans, GET /api/v1/admin/billing/usage, GET /api/v1/admin/billing/organizations/{organization_id}/ledger, GET /api/v1/admin/ops/jobs/{job_id}/run-log, GET /api/v1/admin/ops/jobs/{job_id}/why, GET /api/v1/admin/ops/jobs/{job_id}/repair-trace, POST /api/v1/billing/checkout, POST /api/v1/billing/credits/checkout, POST /api/v1/billing/plan, POST /api/v1/billing/portal, POST /api/v1/webhooks/stripe, GET /api/v1/admin/billing/organizations/{organization_id}/invoices, POST /api/v1/admin/billing/organizations/{organization_id}/invoices, POST /api/v1/admin/billing/meter/sweep, gate SKIPPED, replay 992/992

### `src/meshpipeline/application/build_ledger_data.py` in `rust/build-ledger-data-rs`

- **Status:** gate failed
- **Next step:** fix `size`, then run `rust-anything gate rust/build-ledger-data-rs`
- **Source:** [`src/meshpipeline/application/build_ledger_data.py`](../src/meshpipeline/application/build_ledger_data.py)
- **Crate:** [`rust/build-ledger-data-rs`](../rust/build-ledger-data-rs), Python (`pyo3`): [`src/port.rs`](../rust/build-ledger-data-rs/src/port.rs), [`cases.jsonl`](../rust/build-ledger-data-rs/cases.jsonl), [`rust-anything.json`](../rust/build-ledger-data-rs/rust-anything.json)
- **Recording:** 1684 cases, 612.9 KB
- **Original:** unchanged
- **Last diff:** 1684/1684 cases match, 2026-12-20
- **Last gate:** failed (`size`), 1684/1684 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `field_info`, `fields_of`, `series_of`, `limits_of`, `spread_of`, `histogram_of`, `output_kind`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/application/build_ledger_record.py` in `rust/build-ledger-record-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/build-ledger-record-rs`
- **Source:** [`src/meshpipeline/application/build_ledger_record.py`](../src/meshpipeline/application/build_ledger_record.py)
- **Crate:** [`rust/build-ledger-record-rs`](../rust/build-ledger-record-rs), Python (`pyo3`): [`src/port.rs`](../rust/build-ledger-record-rs/src/port.rs), [`cases.jsonl`](../rust/build-ledger-record-rs/cases.jsonl), [`rust-anything.json`](../rust/build-ledger-record-rs/rust-anything.json)
- **Recording:** 1739 cases, 305.7 KB
- **Original:** unchanged
- **Last diff:** 1739/1739 cases match, 2026-12-20
- **Last gate:** passed, 1739/1739 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `status_of`, `parent_job_of`, `study_of`, `num`, `settings_of`, `measured_of`, `facts_of`, `clean_facts`, `steps_of`, `tries_of`, `count_words`, `summary_of`
- **Kept in the original:** `number_new`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/parts/{sid}/builds, GET /api/v1/parts/{sid}/builds/{n}, GET /api/v1/parts/{sid}/studies, GET /api/v1/parts/{sid}/studies/{study_id}, POST /api/v1/parts/{sid}/studies/{study_id}/stop, GET /api/v1/parts/{sid}/studies/{study_id}/builds/{build}/pictures/{name}, gate SKIPPED, replay 992/992

### `src/meshpipeline/application/change_request.py` in `rust/change-request-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/change-request-rs`
- **Source:** [`src/meshpipeline/application/change_request.py`](../src/meshpipeline/application/change_request.py)
- **Crate:** [`rust/change-request-rs`](../rust/change-request-rs), Python (`pyo3`): [`src/port.rs`](../rust/change-request-rs/src/port.rs), [`cases.jsonl`](../rust/change-request-rs/cases.jsonl), [`rust-anything.json`](../rust/change-request-rs/rust-anything.json)
- **Recording:** 229 cases, 21.7 KB
- **Original:** unchanged
- **Last diff:** 229/229 cases match, 2026-12-20
- **Last gate:** passed, 229/229 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `changed_from`
- **Kept in the original:** `MarkFaces`, `ChangeFacts`, `is_change`, `size_step`, `one_place_words`, `radius_of`, `resolve_marks`, `flags_of_picked`, `picked_faces`, `faces_of`, `separate_spots`, `change_note`, `brief_line`, `change_payload`, `delivered_engine`, `mark_notes`, `review_payload`, `cannot_here`, `nothing_else_asked`, `marks_of`, `upload_gone`, `minutes_of`, `plain_reply`, `said_in_chat`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/application/delivery_manifest.py` in `rust/delivery-manifest-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/delivery-manifest-rs`
- **Source:** [`src/meshpipeline/application/delivery_manifest.py`](../src/meshpipeline/application/delivery_manifest.py)
- **Crate:** [`rust/delivery-manifest-rs`](../rust/delivery-manifest-rs), Python (`pyo3`): [`src/port.rs`](../rust/delivery-manifest-rs/src/port.rs), [`cases.jsonl`](../rust/delivery-manifest-rs/cases.jsonl), [`rust-anything.json`](../rust/delivery-manifest-rs/rust-anything.json)
- **Recording:** 295 cases, 174.7 KB
- **Original:** unchanged
- **Last diff:** 295/295 cases match, 2026-12-20
- **Last gate:** passed, 295/295 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `build_from_entries`, `evidence_gaps`
- **Kept in the original:** `build`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/application/final_result.py` in `rust/final-result-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/final-result-rs`
- **Source:** [`src/meshpipeline/application/final_result.py`](../src/meshpipeline/application/final_result.py)
- **Crate:** [`rust/final-result-rs`](../rust/final-result-rs), Python (`pyo3`): [`src/port.rs`](../rust/final-result-rs/src/port.rs), [`cases.jsonl`](../rust/final-result-rs/cases.jsonl), [`rust-anything.json`](../rust/final-result-rs/rust-anything.json)
- **Recording:** 2201 cases, 4.7 MB
- **Original:** unchanged
- **Last diff:** 2201/2201 cases match, 2026-12-20
- **Last gate:** passed, 2201/2201 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `render_message_dict`, `asks_of`, `review_outcome_of`, `review_concerns_of`, `review_notes_of`
- **Kept in the original:** `TerminalStatus`, `FailureCategory`, `FinalResult`, `RunOutcome`, `StatusDecision`, `merge_durable_facts`, `build_final_result`, `build_cancelled_result`, `with_engine_ladder`, `with_cad_fidelity`, `with_mesh_size`, `mesh_size_record`, `first_pick_line`, `with_repair_lineage`, `with_repair`, `with_review_parked`, `with_review_left`, `with_notes_remarks`, `marks_not_made_words`, `with_mark_results`, `with_lead`, `with_check_said`, `checked_before_line`, `with_review_truncated`, `render_message`, `signoff_lines`, `render_standalone`, `render_change_review`, `worker_lost_result`, `refused_result`, `never_started_result`, `layer_coverage_caveat`, `review_inconclusive_caveat`, `measured_verdict`, `limits_failure_checks`, `measured_verdict_caveat`, `settled_by_measurement`, `reviewer_notes_caveat`, `recorded_review_verdict`, `recorded_review_rule`, `record_verdict`, `cad_fidelity_caveat`, `cad_fidelity_record`, `narrow_passage_caveat`, `part_needs_more_caveat`, `fluid_gap_named_caveat`, `loose_surface_caveat`, `wrapped_surface_caveat`, `delivered_size_m`, `physical_scale_caveat`, `count_noun_of`, `count_words`, `measured_concerns_closing`, `gate_concern_closing`, `review_concerns_closing`, `review_inconclusive_closing`, `past_of_said`, `derive_terminal_status`, `apply_delivery`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/application/projects.py` in `rust/projects-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/projects-rs`
- **Source:** [`src/meshpipeline/application/projects.py`](../src/meshpipeline/application/projects.py)
- **Crate:** [`rust/projects-rs`](../rust/projects-rs), Python (`pyo3`): [`src/port.rs`](../rust/projects-rs/src/port.rs), [`cases.jsonl`](../rust/projects-rs/cases.jsonl), [`rust-anything.json`](../rust/projects-rs/rust-anything.json)
- **Recording:** 583 cases, 79.1 KB
- **Original:** unchanged
- **Last diff:** 583/583 cases match, 2026-12-20
- **Last gate:** passed, 583/583 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `file_title`, `clean_name`, `project_title`
- **Kept in the original:** `run_item`, `group`, `list_projects`, `read_project`, `rename_project`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/projects, GET /api/v1/projects/{session_id}, PATCH /api/v1/projects/{session_id}, GET /api/v1/simulation, GET /api/v1/simulation/{job_id}/artifacts/{artifact_id}/download, GET /api/v1/simulation/{job_id}, GET /api/v1/simulation/{job_id}/surface, GET /api/v1/simulation/{job_id}/repair/surfaces, GET /api/v1/simulation/{job_id}/repair/report.json, GET /api/v1/simulation/{job_id}/section.bin, GET /api/v1/chat, GET /api/v1/chat/attachments/{session_id}/{attachment_id}, GET /api/v1/simulation/{job_id}/report.html, GET /api/v1/simulation/{job_id}/surface.vtk, GET /api/v1/simulation/{job_id}/signoff.html, GET /api/v1/geometry/{session_id}/check/skin, GET /api/v1/geometry/{session_id}/check/edge-health, GET /api/v1/geometry/{session_id}/check/parts/model, GET /api/v1/geometry/{session_id}/check/parts/{name}.png, GET /api/v1/simulation/{job_id}/review, POST /api/v1/simulation/{job_id}/cancel, POST /api/v1/simulation/{job_id}/review/decision, POST /api/v1/simulation/{job_id}/review/run, GET /api/v1/geometry/{session_id}/check, GET /api/v1/geometry/{session_id}/check/plan-sizes, GET /api/v1/geometry/{session_id}/check/thickness, GET /api/v1/geometry/{session_id}/check/shell-surface, POST /api/v1/geometry/{session_id}/check/retry, gate SKIPPED, replay 1019/1019

### `src/meshpipeline/application/version_service.py` in `rust/version-service-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/version-service-rs`
- **Source:** [`src/meshpipeline/application/version_service.py`](../src/meshpipeline/application/version_service.py)
- **Crate:** [`rust/version-service-rs`](../rust/version-service-rs), Python (`pyo3`): [`src/port.rs`](../rust/version-service-rs/src/port.rs), [`cases.jsonl`](../rust/version-service-rs/cases.jsonl), [`rust-anything.json`](../rust/version-service-rs/rust-anything.json)
- **Recording:** 3135 cases, 500.0 KB
- **Original:** unchanged
- **Last diff:** 3135/3135 cases match, 2026-12-20
- **Last gate:** passed, 3135/3135 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `count_words`, `value_words`, `parse_number`, `next_minor`, `shape`, `version_card`, `bundle_prefix`, `family_targets`, `level_band`, `family_budget_words`, `level_scaled`, `with_fix`, `level_fix`, `shared_fix`, `fix_words`, `fix_card_words`, `family_table`
- **Kept in the original:** `VersionError`, `NotFound`, `SqlStore`, `MemoryStore`, `Item`, `store`, `available_items`, `propose`, `make`, `list_versions`, `get_record`, `get_version`, `diff`, `bundle_link`, `delete`, `use_count_probe`, `probed_plan`, `count_test`, `propose_family`, `start_family`, `family_members`, `family_facts`, `family_fix_briefs`, `family_fix_started`, `finish_family`, `study_ended`, `flush_offers`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/parts/{sid}/versions, GET /api/v1/versions/{version_id}, GET /api/v1/versions/{version_id}/diff, GET /api/v1/versions/{version_id}/bundle, DELETE /api/v1/versions/{version_id}, gate SKIPPED, replay 724/724

### `src/meshpipeline/artifact_keys.py` in `rust/artifact-keys-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/artifact-keys-rs`
- **Source:** [`src/meshpipeline/artifact_keys.py`](../src/meshpipeline/artifact_keys.py)
- **Crate:** [`rust/artifact-keys-rs`](../rust/artifact-keys-rs), Python (`pyo3`): [`src/port.rs`](../rust/artifact-keys-rs/src/port.rs), [`cases.jsonl`](../rust/artifact-keys-rs/cases.jsonl), [`rust-anything.json`](../rust/artifact-keys-rs/rust-anything.json)
- **Recording:** 4688 cases, 576.4 KB
- **Original:** unchanged
- **Last diff:** 4688/4688 cases match, 2026-12-20
- **Last gate:** passed, 4688/4688 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `input_key`, `output_key`, `result_key`, `mesh_artifact_key`, `review_seed_key`, `engineer_record_key`, `engineer_timings_key`, `engineer_midrun_key`, `engineer_chat_key`, `export_key`, `repair_report_key`, `signoff_report_key`, `investigation_trace_key`, `repaired_cad_key`, `returned_cad_key`, `held_cad_key`, `held_record_key`, `mesh_hints_key`, `repair_viewer_key`, `result_key_beside`, `progress_key_beside`
- **Kept in the original:** `held_keys`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/cad/repair/triage.py` in `rust/triage-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/triage-rs`
- **Source:** [`src/meshpipeline/cad/repair/triage.py`](../src/meshpipeline/cad/repair/triage.py)
- **Crate:** [`rust/triage-rs`](../rust/triage-rs), Python (`pyo3`): [`src/port.rs`](../rust/triage-rs/src/port.rs), [`cases.jsonl`](../rust/triage-rs/cases.jsonl), [`rust-anything.json`](../rust/triage-rs/rust-anything.json)
- **Recording:** 646 cases, 1.1 MB
- **Original:** unchanged
- **Last diff:** 646/646 cases match, 2026-12-20
- **Last gate:** passed, 646/646 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `recommend_dict`
- **Kept in the original:** `DefectSplit`, `Recommendation`, `defect_from_entity`, `split`, `recommend`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/contracts/api_key.py` in `rust/api-key-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/api-key-rs`
- **Source:** [`src/meshpipeline/contracts/api_key.py`](../src/meshpipeline/contracts/api_key.py)
- **Crate:** [`rust/api-key-rs`](../rust/api-key-rs), Python (`pyo3`): [`src/port.rs`](../rust/api-key-rs/src/port.rs), [`cases.jsonl`](../rust/api-key-rs/cases.jsonl), [`rust-anything.json`](../rust/api-key-rs/rust-anything.json)
- **Recording:** 515 cases, 72.3 KB
- **Original:** unchanged
- **Last diff:** 515/515 cases match, 2026-12-20
- **Last gate:** passed, 515/515 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `hash_secret`, `secret_matches`
- **Kept in the original:** `MintedKey`, `PresentedKey`, `mint`, `parse`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/api-keys, POST /api/v1/api-keys, DELETE /api/v1/api-keys/{key_id}, gate SKIPPED, replay 992/992

### `src/meshpipeline/contracts/body_names.py` in `rust/body-names-rs`

- **Status:** gate failed
- **Next step:** fix `size`, then run `rust-anything gate rust/body-names-rs`
- **Source:** [`src/meshpipeline/contracts/body_names.py`](../src/meshpipeline/contracts/body_names.py)
- **Crate:** [`rust/body-names-rs`](../rust/body-names-rs), Python (`pyo3`): [`src/port.rs`](../rust/body-names-rs/src/port.rs), [`cases.jsonl`](../rust/body-names-rs/cases.jsonl), [`rust-anything.json`](../rust/body-names-rs/rust-anything.json)
- **Recording:** 1444 cases, 164.9 KB
- **Original:** unchanged
- **Last diff:** 1444/1444 cases match, 2026-12-20
- **Last gate:** failed (`size`), 1444/1444 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `readable`, `number`, `name_in`, `said`, `listed`, `is_id_said`, `of_spec`, `of_rows`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/contracts/decision_record.py` in `rust/decision-record-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/decision-record-rs`
- **Source:** [`src/meshpipeline/contracts/decision_record.py`](../src/meshpipeline/contracts/decision_record.py)
- **Crate:** [`rust/decision-record-rs`](../rust/decision-record-rs), Python (`pyo3`): [`src/port.rs`](../rust/decision-record-rs/src/port.rs), [`cases.jsonl`](../rust/decision-record-rs/cases.jsonl), [`rust-anything.json`](../rust/decision-record-rs/rust-anything.json)
- **Recording:** 224 cases, 29.1 KB
- **Original:** unchanged
- **Last diff:** 224/224 cases match, 2026-12-20
- **Last gate:** passed, 224/224 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `sentences`
- **Kept in the original:** `Entry`, `engine_pick`, `engine_pick_source`, `first_pick`, `switch_rule`, `switch`, `switch_source`, `delivery_rule`, `delivered`, `limit_met`, `missed_limits`, `failed_gating`, `verdict`, `work_limit`, `guard`, `replay`, `cited_rules`, `cite`, `cited_for`, `record`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/contracts/display_names.py` in `rust/display-names-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/display-names-rs`
- **Source:** [`src/meshpipeline/contracts/display_names.py`](../src/meshpipeline/contracts/display_names.py)
- **Crate:** [`rust/display-names-rs`](../rust/display-names-rs), Python (`pyo3`): [`src/port.rs`](../rust/display-names-rs/src/port.rs), [`cases.jsonl`](../rust/display-names-rs/cases.jsonl), [`rust-anything.json`](../rust/display-names-rs/rust-anything.json)
- **Recording:** 565 cases, 61.4 KB
- **Original:** unchanged
- **Last diff:** 565/565 cases match, 2026-12-20
- **Last gate:** passed, 565/565 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `engine_builds`, `display_name`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/contracts/element_words.py` in `rust/element-words-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/element-words-rs`
- **Source:** [`src/meshpipeline/contracts/element_words.py`](../src/meshpipeline/contracts/element_words.py)
- **Crate:** [`rust/element-words-rs`](../rust/element-words-rs), Python (`pyo3`): [`src/port.rs`](../rust/element-words-rs/src/port.rs), [`cases.jsonl`](../rust/element-words-rs/cases.jsonl), [`rust-anything.json`](../rust/element-words-rs/rust-anything.json)
- **Recording:** 296 cases, 27.5 KB
- **Original:** unchanged
- **Last diff:** 296/296 cases match, 2026-12-20
- **Last gate:** passed, 296/296 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `says_hex`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/contracts/intake_formats.py` in `rust/intake-formats-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/intake-formats-rs`
- **Source:** [`src/meshpipeline/contracts/intake_formats.py`](../src/meshpipeline/contracts/intake_formats.py)
- **Crate:** [`rust/intake-formats-rs`](../rust/intake-formats-rs), Python (`pyo3`): [`src/port.rs`](../rust/intake-formats-rs/src/port.rs), [`cases.jsonl`](../rust/intake-formats-rs/cases.jsonl), [`rust-anything.json`](../rust/intake-formats-rs/rust-anything.json)
- **Recording:** 1345 cases, 233.8 KB
- **Original:** unchanged
- **Last diff:** 1345/1345 cases match, 2026-12-20
- **Last gate:** passed, 1345/1345 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `staged_name_for`, `declares_units`, `check_mode_of`, `is_cad`, `is_surface`, `refusal_suffix`, `unsupported_message`, `capability_payload`
- **Kept in the original:** `GeometryKind`, `IntakeFormat`, `NativeCadFormat`, `format_for_suffix`, `format_for_key`, `unit_fixing_format`, `geometry_kind`, `native_format_for_suffix`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/client-config, GET /health, gate SKIPPED, replay 724/724

### `src/meshpipeline/contracts/mesh_purpose.py` in `rust/mesh-purpose-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/mesh-purpose-rs`
- **Source:** [`src/meshpipeline/contracts/mesh_purpose.py`](../src/meshpipeline/contracts/mesh_purpose.py)
- **Crate:** [`rust/mesh-purpose-rs`](../rust/mesh-purpose-rs), Python (`pyo3`): [`src/port.rs`](../rust/mesh-purpose-rs/src/port.rs), [`cases.jsonl`](../rust/mesh-purpose-rs/cases.jsonl), [`rust-anything.json`](../rust/mesh-purpose-rs/rust-anything.json)
- **Recording:** 36 cases, 4.4 KB
- **Original:** unchanged
- **Last diff:** 36/36 cases match, 2026-12-20
- **Last gate:** passed, 36/36 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `is_fea_mesh`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/contracts/repair_plain.py` in `rust/repair-plain-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/repair-plain-rs`
- **Source:** [`src/meshpipeline/contracts/repair_plain.py`](../src/meshpipeline/contracts/repair_plain.py)
- **Crate:** [`rust/repair-plain-rs`](../rust/repair-plain-rs), Python (`pyo3`): [`src/port.rs`](../rust/repair-plain-rs/src/port.rs), [`cases.jsonl`](../rust/repair-plain-rs/cases.jsonl), [`rust-anything.json`](../rust/repair-plain-rs/rust-anything.json)
- **Recording:** 589 cases, 69.7 KB
- **Original:** unchanged
- **Last diff:** 589/589 cases match, 2026-12-20
- **Last gate:** passed, 589/589 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `leaks`, `type_key`, `type_words`
- **Kept in the original:** `plain`, `a_or_an`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/contracts/review_outcome.py` in `rust/review-outcome-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/review-outcome-rs`
- **Source:** [`src/meshpipeline/contracts/review_outcome.py`](../src/meshpipeline/contracts/review_outcome.py)
- **Crate:** [`rust/review-outcome-rs`](../rust/review-outcome-rs), Python (`pyo3`): [`src/port.rs`](../rust/review-outcome-rs/src/port.rs), [`cases.jsonl`](../rust/review-outcome-rs/cases.jsonl), [`rust-anything.json`](../rust/review-outcome-rs/rust-anything.json)
- **Recording:** 227 cases, 19.5 KB
- **Original:** unchanged
- **Last diff:** 227/227 cases match, 2026-12-20
- **Last gate:** passed, 227/227 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `normalize_verdict`
- **Kept in the original:** `ReviewVerdict`, `ReviewExecution`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/contracts/true_size.py` in `rust/true-size-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/true-size-rs`
- **Source:** [`src/meshpipeline/contracts/true_size.py`](../src/meshpipeline/contracts/true_size.py)
- **Crate:** [`rust/true-size-rs`](../rust/true-size-rs), Python (`pyo3`): [`src/port.rs`](../rust/true-size-rs/src/port.rs), [`cases.jsonl`](../rust/true-size-rs/cases.jsonl), [`rust-anything.json`](../rust/true-size-rs/rust-anything.json)
- **Recording:** 91 cases, 10.7 KB
- **Original:** unchanged
- **Last diff:** 91/91 cases match, 2026-12-20
- **Last gate:** passed, 91/91 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `plain_factor`, `mm_words`
- **Kept in the original:** `SizeVerdict`, `judge`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/engines/bucket_files.py` in `rust/bucket-files-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/bucket-files-rs`
- **Source:** [`src/meshpipeline/engines/bucket_files.py`](../src/meshpipeline/engines/bucket_files.py)
- **Crate:** [`rust/bucket-files-rs`](../rust/bucket-files-rs), Python (`pyo3`): [`src/port.rs`](../rust/bucket-files-rs/src/port.rs), [`cases.jsonl`](../rust/bucket-files-rs/cases.jsonl), [`rust-anything.json`](../rust/bucket-files-rs/rust-anything.json)
- **Recording:** 269 cases, 37.0 KB
- **Original:** unchanged
- **Last diff:** 269/269 cases match, 2026-12-20
- **Last gate:** passed, 269/269 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `object_key`
- **Kept in the original:** `KeptFileError`, `Kept`, `keepable`, `packable`, `pack`, `write_record`, `write_stand_ins`, `keep`, `clear`, `read_record`, `kept`, `present`, `size`, `raw_chunks`, `fetch`, `packed_chunks`, `bundle_entries`, `bundle_chunks`, `release`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/engines/capability.py` in `rust/capability-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/capability-rs`
- **Source:** [`src/meshpipeline/engines/capability.py`](../src/meshpipeline/engines/capability.py)
- **Crate:** [`rust/capability-rs`](../rust/capability-rs), Python (`pyo3`): [`src/port.rs`](../rust/capability-rs/src/port.rs), [`cases.jsonl`](../rust/capability-rs/cases.jsonl), [`rust-anything.json`](../rust/capability-rs/rust-anything.json)
- **Recording:** 3052 cases, 611.2 KB
- **Original:** unchanged
- **Last diff:** 3052/3052 cases match, 2026-12-20
- **Last gate:** passed, 3052/3052 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `flow_of`, `ladder_order`, `engines_for`, `engines_covering`, `capability_table`, `engine_words`, `form_words`, `flow_words`, `who_can`, `way_on`
- **Kept in the original:** `geometry_form`, `geometry_form_of_state`, `accepts`, `designed_for`, `covers_passages`, `refusal`, `takes_line`, `delivers_line`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/engines/determinism.py` in `rust/determinism-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/determinism-rs`
- **Source:** [`src/meshpipeline/engines/determinism.py`](../src/meshpipeline/engines/determinism.py)
- **Crate:** [`rust/determinism-rs`](../rust/determinism-rs), Python (`pyo3`): [`src/port.rs`](../rust/determinism-rs/src/port.rs), [`cases.jsonl`](../rust/determinism-rs/cases.jsonl), [`rust-anything.json`](../rust/determinism-rs/rust-anything.json)
- **Recording:** 238 cases, 100.9 KB
- **Original:** unchanged
- **Last diff:** 238/238 cases match, 2026-12-20
- **Last gate:** passed, 238/238 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `comparable`
- **Kept in the original:** `threads_for`, `machine_threads`, `gmsh_threads`, `native_environment`, `pin_process_environment`, `snappy_ranks`, `recording`, `note_time_limit`, `note_guard_trip`, `write_guard_trips`, `guard_trips`, `clear_guard_trips`, `mark_attempt_start`, `restore_attempt_start`, `drop_attempt_start`, `note_setting`, `drain_process_notes`, `drain_process_guard_trips`, `workspace_hashes`, `tool_versions`, `cpu_quota`, `stamp`, `write_stamp`, `read_stamp`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/engines/domain_extent_gate.py` in `rust/domain-extent-gate-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/domain-extent-gate-rs`
- **Source:** [`src/meshpipeline/engines/domain_extent_gate.py`](../src/meshpipeline/engines/domain_extent_gate.py)
- **Crate:** [`rust/domain-extent-gate-rs`](../rust/domain-extent-gate-rs), Python (`pyo3`): [`src/port.rs`](../rust/domain-extent-gate-rs/src/port.rs), [`cases.jsonl`](../rust/domain-extent-gate-rs/cases.jsonl), [`rust-anything.json`](../rust/domain-extent-gate-rs/rust-anything.json)
- **Recording:** 1355 cases, 510.7 KB
- **Original:** unchanged
- **Last diff:** 1355/1355 cases match, 2026-12-20
- **Last gate:** passed, 1355/1355 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `manifest_symmetry_faces`, `parse_requested_extents`, `check_domain_extents`, `far_field_exists`, `extent_gate_for_request`
- **Kept in the original:** `ExtentVerdict`, `evaluate_domain_extents`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/engines/fitness.py` in `rust/fitness-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/fitness-rs`
- **Source:** [`src/meshpipeline/engines/fitness.py`](../src/meshpipeline/engines/fitness.py)
- **Crate:** [`rust/fitness-rs`](../rust/fitness-rs), Python (`pyo3`): [`src/port.rs`](../rust/fitness-rs/src/port.rs), [`cases.jsonl`](../rust/fitness-rs/cases.jsonl), [`rust-anything.json`](../rust/fitness-rs/rust-anything.json)
- **Recording:** 825 cases, 102.9 KB
- **Original:** unchanged
- **Last diff:** 825/825 cases match, 2026-12-20
- **Last gate:** passed, 825/825 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `wilson_lower`, `wilson_upper`, `class_levels`, `ranked_engines`
- **Kept in the original:** `Run`, `Table`, `Evidence`, `EngineFit`, `Recommendation`, `handles_through_fluid`, `is_detailed`, `detail_of`, `shape_class`, `shape_words`, `table_from`, `committed_table`, `evidence_for`, `facts_of`, `brief_facts`, `fit_words`, `evidence_words`, `bound_words`, `validity_step`, `quality_step`, `quality_fault`, `recommend`, `flow_ranking`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/engines/purposes.py` in `rust/purposes-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/purposes-rs`
- **Source:** [`src/meshpipeline/engines/purposes.py`](../src/meshpipeline/engines/purposes.py)
- **Crate:** [`rust/purposes-rs`](../rust/purposes-rs), Python (`pyo3`): [`src/port.rs`](../rust/purposes-rs/src/port.rs), [`cases.jsonl`](../rust/purposes-rs/cases.jsonl), [`rust-anything.json`](../rust/purposes-rs/rust-anything.json)
- **Recording:** 2116 cases, 315.1 KB
- **Original:** unchanged
- **Last diff:** 2116/2116 cases match, 2026-12-20
- **Last gate:** passed, 2116/2116 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `purpose_label`, `input_kind_label`, `purpose_keys`, `roles_for_purposes`, `flow_topology`, `topology_of`, `flow_kind_of`, `kinds_admitted_as`
- **Kept in the original:** `Purpose`, `get_purpose`, `is_compatible`, `serving_capabilities`, `engines_producing_topology`, `compatible_purposes`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/engines/quality_criteria.py` in `rust/quality-criteria-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/quality-criteria-rs`
- **Source:** [`src/meshpipeline/engines/quality_criteria.py`](../src/meshpipeline/engines/quality_criteria.py)
- **Crate:** [`rust/quality-criteria-rs`](../rust/quality-criteria-rs), Python (`pyo3`): [`src/port.rs`](../rust/quality-criteria-rs/src/port.rs), [`cases.jsonl`](../rust/quality-criteria-rs/cases.jsonl), [`rust-anything.json`](../rust/quality-criteria-rs/rust-anything.json)
- **Recording:** 1310 cases, 1.2 MB
- **Original:** unchanged
- **Last diff:** 1310/1310 cases match, 2026-12-20
- **Last gate:** passed, 1310/1310 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `evaluate`, `production_grade`, `measurements_from_manifest`, `render_report`, `render_defaults_block`
- **Kept in the original:** `criteria_for`, `gate_declared_criteria`, `human_feedback_axis`, `compose_review_rubric`, `render_review_rubric`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/engines/registry.py` in `rust/registry-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/registry-rs`
- **Source:** [`src/meshpipeline/engines/registry.py`](../src/meshpipeline/engines/registry.py)
- **Crate:** [`rust/registry-rs`](../rust/registry-rs), Python (`pyo3`): [`src/port.rs`](../rust/registry-rs/src/port.rs), [`cases.jsonl`](../rust/registry-rs/cases.jsonl), [`rust-anything.json`](../rust/registry-rs/rust-anything.json)
- **Recording:** 2535 cases, 570.6 KB
- **Original:** unchanged
- **Last diff:** 2535/2535 cases match, 2026-12-20
- **Last gate:** passed, 2535/2535 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `engine_names`, `all_engine_names`, `default_engine`, `engine_label`, `catalog_menu`, `validate_engine_params`, `resolve_engine_params`, `engines_producing_topology`, `engines_reworking_a_kept_base`, `engines_allowing`
- **Kept in the original:** `UnknownEngineError`, `get_spec`, `spec_or_default`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/errors.py` in `rust/errors-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/errors-rs`
- **Source:** [`src/meshpipeline/errors.py`](../src/meshpipeline/errors.py)
- **Crate:** [`rust/errors-rs`](../rust/errors-rs), Python (`pyo3`): [`src/port.rs`](../rust/errors-rs/src/port.rs), [`cases.jsonl`](../rust/errors-rs/cases.jsonl), [`rust-anything.json`](../rust/errors-rs/rust-anything.json)
- **Recording:** 390 cases, 103.7 KB
- **Original:** unchanged
- **Last diff:** 390/390 cases match, 2026-12-20
- **Last gate:** passed, 390/390 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `user_message_for`, `failed_reason_for`
- **Kept in the original:** `FailureClass`, `SystemFailure`, `is_database_busy`, `classify_exception`, `classify_api_failure`, `record_dead_letter`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/persistence/repair_job_state.py` in `rust/repair-job-state-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/repair-job-state-rs`
- **Source:** [`src/meshpipeline/persistence/repair_job_state.py`](../src/meshpipeline/persistence/repair_job_state.py)
- **Crate:** [`rust/repair-job-state-rs`](../rust/repair-job-state-rs), Python (`pyo3`): [`src/port.rs`](../rust/repair-job-state-rs/src/port.rs), [`cases.jsonl`](../rust/repair-job-state-rs/cases.jsonl), [`rust-anything.json`](../rust/repair-job-state-rs/rust-anything.json)
- **Recording:** 476 cases, 67.6 KB
- **Original:** unchanged
- **Last diff:** 476/476 cases match, 2026-12-20
- **Last gate:** passed, 476/476 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `legal_sources`, `is_legal`, `is_terminal`, `awaits_human`, `is_blocked`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/admin/repair/queue, GET /api/v1/admin/repair/throughput, GET /api/v1/admin/repair/jobs/{job_id}, POST /api/v1/admin/repair/jobs/{job_id}/assign, POST /api/v1/admin/repair/jobs/{job_id}/decide, POST /api/v1/admin/repair/jobs/{job_id}/standalone, gate SKIPPED, replay 992/992

### `src/meshpipeline/persistence/repositories/tenant_scope.py` in `rust/tenant-scope-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/tenant-scope-rs`
- **Source:** [`src/meshpipeline/persistence/repositories/tenant_scope.py`](../src/meshpipeline/persistence/repositories/tenant_scope.py)
- **Crate:** [`rust/tenant-scope-rs`](../rust/tenant-scope-rs), Python (`pyo3`): [`src/port.rs`](../rust/tenant-scope-rs/src/port.rs), [`cases.jsonl`](../rust/tenant-scope-rs/cases.jsonl), [`rust-anything.json`](../rust/tenant-scope-rs/rust-anything.json)
- **Recording:** 499 cases, 62.9 KB
- **Original:** unchanged
- **Last diff:** 499/499 cases match, 2026-12-20
- **Last gate:** passed, 499/499 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `parsed_organization_id`, `stamp`
- **Kept in the original:** `scope`
- **Switched on:** no
- **Last change:** 2026-12-20: wired to GET /api/v1/organization, GET /api/v1/organization/repair-settings, PUT /api/v1/organization/repair-settings, GET /api/v1/organization/meshing-standard, POST /api/v1/ws/ticket, POST /api/v1/ws/chat-ticket, GET /api/v1/account/export, POST /api/v1/account/erasure, PUT /api/v1/organization/meshing-standard, POST /auth/session, gate SKIPPED, replay 1035/1035

### `src/meshpipeline/pipeline/repair_goal.py` in `rust/repair-goal-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/repair-goal-rs`
- **Source:** [`src/meshpipeline/pipeline/repair_goal.py`](../src/meshpipeline/pipeline/repair_goal.py)
- **Crate:** [`rust/repair-goal-rs`](../rust/repair-goal-rs), Python (`pyo3`): [`src/port.rs`](../rust/repair-goal-rs/src/port.rs), [`cases.jsonl`](../rust/repair-goal-rs/cases.jsonl), [`rust-anything.json`](../rust/repair-goal-rs/rust-anything.json)
- **Recording:** 47 cases, 6.8 KB
- **Original:** unchanged
- **Last diff:** 47/47 cases match, 2026-12-20
- **Last gate:** passed, 47/47 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `choice_of`
- **Kept in the original:** `GoalRequestError`, `GoalRequest`, `posture`, `parse`, `from_state`, `repair_off`, `bypass_review`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/render/mesh_report.py` in `rust/mesh-report-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/mesh-report-rs`
- **Source:** [`src/meshpipeline/render/mesh_report.py`](../src/meshpipeline/render/mesh_report.py)
- **Crate:** [`rust/mesh-report-rs`](../rust/mesh-report-rs), Python (`pyo3`): [`src/port.rs`](../rust/mesh-report-rs/src/port.rs), [`cases.jsonl`](../rust/mesh-report-rs/cases.jsonl), [`rust-anything.json`](../rust/mesh-report-rs/rust-anything.json)
- **Recording:** 287 cases, 1013.9 KB
- **Original:** unchanged
- **Last diff:** 287/287 cases match, 2026-12-20
- **Last gate:** passed, 287/287 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `mesh_report_html`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/render/repair_report.py` in `rust/repair-report-rs`

- **Status:** gate failed
- **Next step:** fix `size`, then run `rust-anything gate rust/repair-report-rs`
- **Source:** [`src/meshpipeline/render/repair_report.py`](../src/meshpipeline/render/repair_report.py)
- **Crate:** [`rust/repair-report-rs`](../rust/repair-report-rs), Python (`pyo3`): [`src/port.rs`](../rust/repair-report-rs/src/port.rs), [`cases.jsonl`](../rust/repair-report-rs/cases.jsonl), [`rust-anything.json`](../rust/repair-report-rs/rust-anything.json)
- **Recording:** 249 cases, 137.7 KB
- **Original:** unchanged
- **Last diff:** 249/249 cases match, 2026-12-20
- **Last gate:** failed (`size`), 249/249 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `repair_report_html`
- **Kept in the original:** `key_rows`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/render/signoff_report.py` in `rust/signoff-report-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/signoff-report-rs`
- **Source:** [`src/meshpipeline/render/signoff_report.py`](../src/meshpipeline/render/signoff_report.py)
- **Crate:** [`rust/signoff-report-rs`](../rust/signoff-report-rs), Python (`pyo3`): [`src/port.rs`](../rust/signoff-report-rs/src/port.rs), [`cases.jsonl`](../rust/signoff-report-rs/cases.jsonl), [`rust-anything.json`](../rust/signoff-report-rs/rust-anything.json)
- **Recording:** 305 cases, 167.1 KB
- **Original:** unchanged
- **Last diff:** 305/305 cases match, 2026-12-20
- **Last gate:** passed, 305/305 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `with_check`
- **Kept in the original:** `past_words`, `view_facts`, `asks_of`, `no_empty_leads`, `facts_of`, `none_past_words`, `signoff_html`
- **Switched on:** no
- **Last change:** none

### `src/meshpipeline/render/vtk_export.py` in `rust/vtk-export-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/vtk-export-rs`
- **Source:** [`src/meshpipeline/render/vtk_export.py`](../src/meshpipeline/render/vtk_export.py)
- **Crate:** [`rust/vtk-export-rs`](../rust/vtk-export-rs), Python (`pyo3`): [`src/port.rs`](../rust/vtk-export-rs/src/port.rs), [`cases.jsonl`](../rust/vtk-export-rs/cases.jsonl), [`rust-anything.json`](../rust/vtk-export-rs/rust-anything.json)
- **Recording:** 88 cases, 65.8 KB
- **Original:** unchanged
- **Last diff:** 88/88 cases match, 2026-12-20
- **Last gate:** passed, 88/88 cases match, 2026-12-20
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `surface_to_vtk`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

Regenerate with `rust-anything map --write`. Commit this file: when the original changes upstream, the next map marks every port whose recording it outdated.
