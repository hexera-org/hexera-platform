-- Deterministic seed for the local recording database (hexera-record-postgres-1).
-- Load into an EMPTY, migrated database (run rust/tools/db_reset.sh first):
--   docker exec -i hexera-record-postgres-1 psql -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline < rust/tools/seed.sql
-- Fixed UUIDs and timestamps only (no now(), no random); made-up data only.
--
-- Tenants
--   org A 0a000000-...-0001 "Bracket Works": recorder@example.com (owner, created first),
--         recorder-user (the API's local X-User-Id identity, member). Data owner_id = 'recorder-user'.
--   org B 0b000000-...-0001 "Other Labs":    other@example.com (owner). Data owner_id = 'other@example.com'.
-- Notes
--   * The jobstatus enum has no "completed"; finished jobs are 'succeeded'.
--   * chat_sessions has only a BEFORE UPDATE trigger on updated_at, so inserted values are kept.
--   * Sessions 0a5e0000-...-0004 and -0005 tie on updated_at (the list falls back to id DESC: -0005 first).
--   * Session -0007 has neither geometry_source_id nor name: it must NOT appear as a part, and it has
--     the newest updated_at so a missing filter is visible at the top of the list.

BEGIN;

-- ---------------------------------------------------------------- organizations
INSERT INTO organizations (id, name, slug, created_at, plan, subscription_status, repair_auto_accept_allowed) VALUES
  ('0a000000-0000-4000-8000-000000000001', 'Bracket Works', 'bracket-works', '2026-01-05 09:00:00+00', '', '', false),
  ('0b000000-0000-4000-8000-000000000001', 'Other Labs',    'other-labs',    '2026-01-06 09:00:00+00', '', '', false);

-- ---------------------------------------------------------------- users
INSERT INTO users (id, firebase_uid, email, name, email_verified_at, last_login_at, created_at) VALUES
  ('0a0a0000-0000-4000-8000-000000000001', 'fb-recorder-0001', 'recorder@example.com', 'Rita Recorder',
   '2026-01-05 09:05:00+00', '2026-03-12 08:00:00+00', '2026-01-05 09:01:00+00'),
  ('0a0a0000-0000-4000-8000-000000000002', NULL,               'recorder-user',        'Local Recorder',
   NULL, NULL, '2026-01-05 09:02:00+00'),
  ('0b0b0000-0000-4000-8000-000000000001', 'fb-other-0001',    'other@example.com',    'Otto Other',
   '2026-01-06 09:05:00+00', '2026-03-12 09:00:00+00', '2026-01-06 09:01:00+00');

-- ---------------------------------------------------------------- memberships
INSERT INTO memberships (id, user_id, organization_id, role, created_at) VALUES
  ('0a3e0000-0000-4000-8000-000000000001', '0a0a0000-0000-4000-8000-000000000001', '0a000000-0000-4000-8000-000000000001', 'owner',  '2026-01-05 09:01:30+00'),
  ('0a3e0000-0000-4000-8000-000000000002', '0a0a0000-0000-4000-8000-000000000002', '0a000000-0000-4000-8000-000000000001', 'member', '2026-01-05 09:02:30+00'),
  ('0b3e0000-0000-4000-8000-000000000001', '0b0b0000-0000-4000-8000-000000000001', '0b000000-0000-4000-8000-000000000001', 'owner',  '2026-01-06 09:01:30+00');

-- ---------------------------------------------------------------- geometry_sources
INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, sha256, size_bytes, created_at) VALUES
  ('0a90e000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'Bracket.step',        '.step',
   'sources/0a000000/0a90e000-0001/Bracket.step',
   '1111111111111111111111111111111111111111111111111111111111111111', 184320,  '2026-03-01 10:00:00+00'),
  ('0a90e000-0000-4000-8000-000000000002', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'Elbow_pipe.stp',      '.stp',
   'sources/0a000000/0a90e000-0002/Elbow_pipe.stp',
   '2222222222222222222222222222222222222222222222222222222222222222', 92160,   '2026-03-01 11:00:00+00'),
  ('0a90e000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'Impeller.stl',        '.stl',
   'sources/0a000000/0a90e000-0003/Impeller.stl',
   '3333333333333333333333333333333333333333333333333333333333333333', 2457600, '2026-03-02 10:00:00+00'),
  ('0a90e000-0000-4000-8000-000000000004', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'Wärmetauscher.step',  '.step',
   'sources/0a000000/0a90e000-0004/waermetauscher.step',
   '4444444444444444444444444444444444444444444444444444444444444444', 512000,  '2026-03-02 11:00:00+00'),
  ('0a90e000-0000-4000-8000-000000000005', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'Wing_section.STEP',   '.step',
   'sources/0a000000/0a90e000-0005/Wing_section.STEP',
   '5555555555555555555555555555555555555555555555555555555555555555', 307200,  '2026-03-03 10:00:00+00'),
  ('0a90e000-0000-4000-8000-000000000006', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'Fin_plate.stl',       '.stl',
   'sources/0a000000/0a90e000-0006/Fin_plate.stl',
   '6666666666666666666666666666666666666666666666666666666666666666', 819200,  '2026-03-03 11:00:00+00'),
  ('0b90e000-0000-4000-8000-000000000001', 'other@example.com', '0b000000-0000-4000-8000-000000000001', 'Pump_casing.step', '.step',
   'sources/0b000000/0b90e000-0001/Pump_casing.step',
   'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', 409600,  '2026-03-04 10:00:00+00');

-- ---------------------------------------------------------------- simulation_jobs
-- Inserted before chat_sessions because chat_sessions.job_id references them.
-- dispatch_payload.session_id is the chat session's id as text (expression index ix_simulation_jobs_payload_session).
-- final_result is a readable v5 record (schema_version 5; reviewer_verdict present exactly when
-- review_execution = 'completed') carrying the projects list keys:
-- status, reviewer_verdict, requirement_caveats, failure_category, purpose, mesh_size.
INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, ended_at,
                             current_attempt, workspace_purged, failed_reason, geometry_source_id,
                             dispatch_payload, final_result, pipeline_backend, dispute_operation_key, cancel_reason) VALUES
  -- j1: succeeded, structural, solid mesh (session 1)
  ('0a10b000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'succeeded',
   '2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00', '2026-03-05 10:01:00+00', '2026-03-05 10:20:00+00',
   1, false, NULL, '0a90e000-0000-4000-8000-000000000001',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000001", "purpose": "structural", "domain": "structural bracket"}',
   '{"schema_version": 5, "job_id": "0a10b000-0000-4000-8000-000000000001", "owner_id": "recorder-user", "status": "succeeded",
     "engine": "gmsh", "purpose": "structural", "executor_success": true, "reviewer_verdict": "passed", "review_execution": "completed",
     "outcome_code": "success", "failure_category": null, "attempts": 1, "attempts_max": 3, "required_ready": true,
     "delivered_types": ["mesh", "viewer_data"], "requirement_caveats": [],
     "mesh_size": {"rule": "RUN-19", "cells": 48211, "noun": "elements", "engine_words": "Quadratic tetrahedra (10-node)"},
     "finalized_at": "2026-03-05T10:20:00+00:00"}',
   'local', NULL, NULL),
  -- j2: succeeded, internal CFD, with a requirement caveat (session 2)
  ('0a10b000-0000-4000-8000-000000000002', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'succeeded',
   '2026-03-05 11:00:00+00', '2026-03-05 11:40:00+00', '2026-03-05 11:02:00+00', '2026-03-05 11:40:00+00',
   1, false, NULL, '0a90e000-0000-4000-8000-000000000002',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000002", "purpose": "internal_cfd", "domain": "elbow internal flow"}',
   '{"schema_version": 5, "job_id": "0a10b000-0000-4000-8000-000000000002", "owner_id": "recorder-user", "status": "succeeded",
     "engine": "snappy", "purpose": "internal_cfd", "executor_success": true, "reviewer_verdict": "passed", "review_execution": "completed",
     "outcome_code": "success", "failure_category": null, "attempts": 1, "attempts_max": 3, "required_ready": true,
     "delivered_types": ["mesh", "viewer_data"],
     "requirement_caveats": [{"kind": "gate_concern", "rule": "LOOSE-1", "loose_faces": 3, "solids": 1, "area_share": 0.02,
                              "words": "3 faces in no solid were left out of the mesh."}],
     "mesh_size": {"rule": "RUN-19", "cells": 612400, "noun": "cells"},
     "finalized_at": "2026-03-05T11:40:00+00:00"}',
   'local', NULL, NULL),
  -- j3: failed, mesh_generation (session 3)
  ('0a10b000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'failed',
   '2026-03-06 09:00:00+00', '2026-03-06 09:30:00+00', '2026-03-06 09:01:00+00', '2026-03-06 09:30:00+00',
   3, false, 'mesh_generation', '0a90e000-0000-4000-8000-000000000003',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000003", "purpose": "external_cfd", "domain": ""}',
   '{"schema_version": 5, "job_id": "0a10b000-0000-4000-8000-000000000003", "owner_id": "recorder-user", "status": "failed",
     "engine": "cfmesh", "purpose": "external_cfd", "executor_success": false, "reviewer_verdict": null, "review_execution": "not_reached",
     "outcome_code": "native_execution_failed", "failure_category": "native_execution_failed", "attempts": 3, "attempts_max": 3,
     "required_ready": false, "delivered_types": [], "requirement_caveats": [], "mesh_size": {},
     "failure_cause": "surface_not_closed", "failure_detail": "The surface has 4 open edges.",
     "finalized_at": "2026-03-06T09:30:00+00:00"}',
   'local', NULL, NULL),
  -- j4: running (session 4, Wärmetauscher)
  ('0a10b000-0000-4000-8000-000000000004', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'running',
   '2026-03-07 10:00:00+00', '2026-03-07 10:05:00+00', '2026-03-07 10:01:00+00', NULL,
   1, false, NULL, '0a90e000-0000-4000-8000-000000000004',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000004", "purpose": "internal_cfd", "domain": "heat exchanger"}',
   NULL, 'local', NULL, NULL),
  -- j5: queued (session 5)
  ('0a10b000-0000-4000-8000-000000000005', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'queued',
   '2026-03-07 11:00:00+00', '2026-03-07 11:00:00+00', NULL, NULL,
   0, false, NULL, '0a90e000-0000-4000-8000-000000000005',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000005", "purpose": "external_cfd", "domain": "external aero"}',
   NULL, NULL, NULL, NULL),
  -- j6: succeeded rerun of j1 (second look), dispute_operation_key set (session 1)
  ('0a10b000-0000-4000-8000-000000000006', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'succeeded',
   '2026-03-08 10:00:00+00', '2026-03-08 10:25:00+00', '2026-03-08 10:01:00+00', '2026-03-08 10:25:00+00',
   1, false, NULL, '0a90e000-0000-4000-8000-000000000001',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000001", "purpose": "structural", "domain": "structural bracket",
     "user_dispute": {"of_job_id": "0a10b000-0000-4000-8000-000000000001", "mode": "rebuild"}}',
   '{"schema_version": 5, "job_id": "0a10b000-0000-4000-8000-000000000006", "owner_id": "recorder-user", "status": "succeeded",
     "engine": "gmsh", "purpose": "structural", "executor_success": true, "reviewer_verdict": "passed", "review_execution": "completed",
     "outcome_code": "success", "failure_category": null, "attempts": 1, "attempts_max": 3, "required_ready": true,
     "delivered_types": ["mesh", "viewer_data"], "requirement_caveats": [],
     "mesh_size": {"rule": "RUN-19", "cells": 30544, "noun": "shell elements", "engine_words": "Shell and solid mesh"},
     "finalized_at": "2026-03-08T10:25:00+00:00"}',
   'local', 'dispute-0a10b000-0001-rebuild-1', NULL),
  -- j7: failed, reviewer_rejected (session 8)
  ('0a10b000-0000-4000-8000-000000000007', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'failed',
   '2026-03-08 12:00:00+00', '2026-03-08 12:45:00+00', '2026-03-08 12:01:00+00', '2026-03-08 12:45:00+00',
   2, false, 'reviewer_rejected', '0a90e000-0000-4000-8000-000000000006',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000008", "purpose": "structural", "domain": "fin plate"}',
   '{"schema_version": 5, "job_id": "0a10b000-0000-4000-8000-000000000007", "owner_id": "recorder-user", "status": "failed",
     "engine": "gmsh", "purpose": "structural", "executor_success": true, "reviewer_verdict": "failed", "review_execution": "completed",
     "outcome_code": "review_rejected", "failure_category": "review_rejected", "attempts": 2, "attempts_max": 3,
     "required_ready": false, "delivered_types": [], "requirement_caveats": [],
     "mesh_size": {"rule": "RUN-19", "cells": 15210, "noun": "elements"},
     "finalized_at": "2026-03-08T12:45:00+00:00"}',
   'local', NULL, NULL),
  -- j8: succeeded, external CFD (session 5, older run than j5)
  ('0a10b000-0000-4000-8000-000000000008', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'succeeded',
   '2026-03-04 15:00:00+00', '2026-03-04 15:50:00+00', '2026-03-04 15:01:00+00', '2026-03-04 15:50:00+00',
   1, false, NULL, '0a90e000-0000-4000-8000-000000000005',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000005", "purpose": "external_cfd", "domain": "external aero"}',
   '{"schema_version": 5, "job_id": "0a10b000-0000-4000-8000-000000000008", "owner_id": "recorder-user", "status": "succeeded",
     "engine": "snappy", "purpose": "external_cfd", "executor_success": true, "reviewer_verdict": "passed", "review_execution": "completed",
     "outcome_code": "success", "failure_category": null, "attempts": 1, "attempts_max": 3, "required_ready": true,
     "delivered_types": ["mesh", "viewer_data"], "requirement_caveats": [],
     "mesh_size": {"rule": "RUN-19", "cells": 1204800, "noun": "cells"},
     "finalized_at": "2026-03-04T15:50:00+00:00"}',
   'local', NULL, NULL),
  -- j9: failed, unhandled, no geometry source recorded (session 6, the name-only part)
  ('0a10b000-0000-4000-8000-000000000009', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'failed',
   '2026-03-09 08:00:00+00', '2026-03-09 08:10:00+00', '2026-03-09 08:01:00+00', '2026-03-09 08:10:00+00',
   1, false, 'unhandled', NULL,
   '{"session_id": "0a5e0000-0000-4000-8000-000000000006", "purpose": "structural", "domain": "named concept"}',
   '{"schema_version": 5, "job_id": "0a10b000-0000-4000-8000-000000000009", "owner_id": "recorder-user", "status": "failed",
     "engine": "gmsh", "purpose": "structural", "executor_success": false, "reviewer_verdict": null, "review_execution": "not_reached",
     "outcome_code": "authoring_failed", "failure_category": "authoring_failed", "attempts": 1, "attempts_max": 3,
     "required_ready": false, "delivered_types": [], "requirement_caveats": [], "mesh_size": {},
     "finalized_at": "2026-03-09T08:10:00+00:00"}',
   'local', NULL, NULL),
  -- j10: queued, payload without a domain (session 3, newer than j3)
  ('0a10b000-0000-4000-8000-000000000010', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'queued',
   '2026-03-09 09:00:00+00', '2026-03-09 09:00:00+00', NULL, NULL,
   0, false, NULL, '0a90e000-0000-4000-8000-000000000003',
   '{"session_id": "0a5e0000-0000-4000-8000-000000000003", "purpose": "external_cfd"}',
   NULL, NULL, NULL, NULL),
  -- org B: jB1 succeeded, jB2 failed
  ('0b10b000-0000-4000-8000-000000000001', 'other@example.com', '0b000000-0000-4000-8000-000000000001', 'succeeded',
   '2026-03-06 14:00:00+00', '2026-03-06 14:30:00+00', '2026-03-06 14:01:00+00', '2026-03-06 14:30:00+00',
   1, false, NULL, '0b90e000-0000-4000-8000-000000000001',
   '{"session_id": "0b5e0000-0000-4000-8000-000000000001", "purpose": "internal_cfd", "domain": "pump casing"}',
   '{"schema_version": 5, "job_id": "0b10b000-0000-4000-8000-000000000001", "owner_id": "other@example.com", "status": "succeeded",
     "engine": "snappy", "purpose": "internal_cfd", "executor_success": true, "reviewer_verdict": "passed", "review_execution": "completed",
     "outcome_code": "success", "failure_category": null, "attempts": 1, "attempts_max": 3, "required_ready": true,
     "delivered_types": ["mesh"], "requirement_caveats": [],
     "mesh_size": {"rule": "RUN-19", "cells": 220000, "noun": "cells"},
     "finalized_at": "2026-03-06T14:30:00+00:00"}',
   'local', NULL, NULL),
  ('0b10b000-0000-4000-8000-000000000002', 'other@example.com', '0b000000-0000-4000-8000-000000000001', 'failed',
   '2026-03-07 14:00:00+00', '2026-03-07 14:20:00+00', '2026-03-07 14:01:00+00', '2026-03-07 14:20:00+00',
   1, false, 'api_failure', NULL,
   '{"session_id": "0b5e0000-0000-4000-8000-000000000002", "purpose": "structural", "domain": "other mount"}',
   '{"schema_version": 5, "job_id": "0b10b000-0000-4000-8000-000000000002", "owner_id": "other@example.com", "status": "failed",
     "engine": "gmsh", "purpose": "structural", "executor_success": false, "reviewer_verdict": null, "review_execution": "not_reached",
     "outcome_code": "delivery_failed", "failure_category": "delivery_failed", "attempts": 1, "attempts_max": 3,
     "required_ready": false, "delivered_types": [], "requirement_caveats": [], "mesh_size": {},
     "finalized_at": "2026-03-07T14:20:00+00:00"}',
   'local', NULL, NULL);

-- ---------------------------------------------------------------- chat_sessions
INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, purpose, domain, name,
                           geometry_source_id, job_id, created_at, updated_at) VALUES
  -- s1: part (Bracket.step), linked to its latest run j6
  ('0a5e0000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   '[{"role": "user", "content": "Mesh this bracket for a static load case."}, {"role": "assistant", "content": "Understood: a structural mesh of Bracket.step."}]',
   '[]', true, 'structural', 'structural bracket', NULL,
   '0a90e000-0000-4000-8000-000000000001', '0a10b000-0000-4000-8000-000000000006',
   '2026-03-01 10:01:00+00', '2026-03-10 12:00:00+00'),
  -- s2: part (Elbow_pipe.stp), linked to j2
  ('0a5e0000-0000-4000-8000-000000000002', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   '[{"role": "user", "content": "Internal flow through this elbow, please."}]',
   '[]', true, 'internal_cfd', 'elbow internal flow', NULL,
   '0a90e000-0000-4000-8000-000000000002', '0a10b000-0000-4000-8000-000000000002',
   '2026-03-01 11:01:00+00', '2026-03-09 12:00:00+00'),
  -- s3: part (Impeller.stl), domain NULL, linked to failed j3
  ('0a5e0000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   '[]', '[]', true, 'external_cfd', NULL, NULL,
   '0a90e000-0000-4000-8000-000000000003', '0a10b000-0000-4000-8000-000000000003',
   '2026-03-02 10:01:00+00', '2026-03-08 12:00:00+00'),
  -- s4: part (Wärmetauscher.step), ties with s5 on updated_at; linked to running j4
  ('0a5e0000-0000-4000-8000-000000000004', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   '[]', '[]', true, 'internal_cfd', 'heat exchanger', NULL,
   '0a90e000-0000-4000-8000-000000000004', '0a10b000-0000-4000-8000-000000000004',
   '2026-03-02 11:01:00+00', '2026-03-07 12:00:00+00'),
  -- s5: part (Wing_section.STEP), ties with s4 on updated_at; not linked by job_id (runs j5, j8 point at it via payload)
  ('0a5e0000-0000-4000-8000-000000000005', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   '[]', '[]', true, 'external_cfd', 'external aero', NULL,
   '0a90e000-0000-4000-8000-000000000005', NULL,
   '2026-03-03 10:01:00+00', '2026-03-07 12:00:00+00'),
  -- s6: part by NAME only (no geometry), domain NULL
  ('0a5e0000-0000-4000-8000-000000000006', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   '[]', '[]', false, NULL, NULL, 'Gearbox concept',
   NULL, NULL,
   '2026-03-03 12:00:00+00', '2026-03-06 12:00:00+00'),
  -- s7: NOT a part (no geometry, no name); newest updated_at on purpose
  ('0a5e0000-0000-4000-8000-000000000007', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   '[{"role": "user", "content": "Hello?"}]', '[]', false, NULL, 'scratch', NULL,
   NULL, NULL,
   '2026-03-11 09:00:00+00', '2026-03-11 12:00:00+00'),
  -- s8: part with both a geometry source and a renamed name; linked to failed j7
  ('0a5e0000-0000-4000-8000-000000000008', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   '[]', '[]', true, 'structural', 'fin plate', 'Fin plate v2',
   '0a90e000-0000-4000-8000-000000000006', '0a10b000-0000-4000-8000-000000000007',
   '2026-03-03 11:01:00+00', '2026-03-05 12:00:00+00'),
  -- org B
  ('0b5e0000-0000-4000-8000-000000000001', 'other@example.com', '0b000000-0000-4000-8000-000000000001',
   '[]', '[]', true, 'internal_cfd', 'pump casing', NULL,
   '0b90e000-0000-4000-8000-000000000001', '0b10b000-0000-4000-8000-000000000001',
   '2026-03-04 10:01:00+00', '2026-03-12 12:00:00+00'),
  ('0b5e0000-0000-4000-8000-000000000002', 'other@example.com', '0b000000-0000-4000-8000-000000000001',
   '[]', '[]', true, 'structural', 'other mount', 'Other mount',
   NULL, '0b10b000-0000-4000-8000-000000000002',
   '2026-03-04 11:00:00+00', '2026-03-12 13:00:00+00');

-- ---------------------------------------------------------------- part_builds
INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, parent_build_id, status, engine,
                         started_by, started_at, ended_at, summary, final, created_at, updated_at) VALUES
  ('0a8b0000-0000-4000-8000-000000000001', '0a5e0000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   1, '0a10b000-0000-4000-8000-000000000001', NULL, 'passed', 'gmsh', 'user',
   '2026-03-05 10:01:00+00', '2026-03-05 10:20:00+00', 'Solid mesh delivered.', false,
   '2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00'),
  ('0a8b0000-0000-4000-8000-000000000002', '0a5e0000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   2, '0a10b000-0000-4000-8000-000000000006', '0a8b0000-0000-4000-8000-000000000001', 'passed', 'gmsh', 'user',
   '2026-03-08 10:01:00+00', '2026-03-08 10:25:00+00', 'Rebuilt as a shell mesh.', true,
   '2026-03-08 10:00:00+00', '2026-03-08 10:25:00+00'),
  ('0a8b0000-0000-4000-8000-000000000003', '0a5e0000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   1, '0a10b000-0000-4000-8000-000000000003', NULL, 'not_delivered', 'cfmesh', 'user',
   '2026-03-06 09:01:00+00', '2026-03-06 09:30:00+00', 'The surface has open edges.', false,
   '2026-03-06 09:00:00+00', '2026-03-06 09:30:00+00'),
  -- the statuses migrations 0032 and 0033 added
  ('0a8b0000-0000-4000-8000-000000000004', '0a5e0000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   2, NULL, '0a8b0000-0000-4000-8000-000000000003', 'concerns', 'cfmesh', 'user',
   '2026-03-06 10:01:00+00', '2026-03-06 10:30:00+00', 'Delivered with one check left open.', false,
   '2026-03-06 10:00:00+00', '2026-03-06 10:30:00+00'),
  ('0a8b0000-0000-4000-8000-000000000005', '0a5e0000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
   3, NULL, '0a8b0000-0000-4000-8000-000000000004', 'not_reviewed', 'cfmesh', 'user',
   '2026-03-06 11:01:00+00', '2026-03-06 11:30:00+00', 'Delivered, not reviewed.', false,
   '2026-03-06 11:00:00+00', '2026-03-06 11:30:00+00');

COMMIT;

-- credit ledger (rust port recordings): 31 entries for org A (pagination), 1 for org B. No two share a
-- timestamp: the account export reads the ledger without a tiebreaker, so a tie would make its order random.
BEGIN;
INSERT INTO credit_ledger (id, organization_id, entry_type, amount, reason, created_at, metered_at, overage) VALUES
('0c1e0000-0000-4000-8000-000000000000', '0a000000-0000-4000-8000-000000000001', 'grant', 1000, 'signup_grant', '2026-11-01 00:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000001', '0a000000-0000-4000-8000-000000000001', 'debit', -11, 'mesh_job', '2026-11-01 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000002', '0a000000-0000-4000-8000-000000000001', 'debit', -12, 'mesh_job', '2026-11-02 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000003', '0a000000-0000-4000-8000-000000000001', 'refund', 13, 'job_failed_refund', '2026-11-02 01:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000004', '0a000000-0000-4000-8000-000000000001', 'debit', -14, 'repair', '2026-11-03 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000005', '0a000000-0000-4000-8000-000000000001', 'grant', 1000, 'signup_grant', '2026-11-03 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000006', '0a000000-0000-4000-8000-000000000001', 'debit', -16, 'mesh_job', '2026-11-04 00:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000007', '0a000000-0000-4000-8000-000000000001', 'debit', -17, 'mesh_job', '2026-11-04 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000008', '0a000000-0000-4000-8000-000000000001', 'refund', 18, 'job_failed_refund', '2026-11-05 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000009', '0a000000-0000-4000-8000-000000000001', 'debit', -19, 'repair', '2026-11-05 01:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000010', '0a000000-0000-4000-8000-000000000001', 'grant', 1000, 'signup_grant', '2026-11-06 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000011', '0a000000-0000-4000-8000-000000000001', 'debit', -21, 'mesh_job', '2026-11-06 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000012', '0a000000-0000-4000-8000-000000000001', 'debit', -22, 'mesh_job', '2026-11-07 00:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000013', '0a000000-0000-4000-8000-000000000001', 'refund', 23, 'job_failed_refund', '2026-11-07 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000014', '0a000000-0000-4000-8000-000000000001', 'debit', -24, 'repair', '2026-11-08 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000015', '0a000000-0000-4000-8000-000000000001', 'grant', 1000, 'signup_grant', '2026-11-08 01:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000016', '0a000000-0000-4000-8000-000000000001', 'debit', -26, 'mesh_job', '2026-11-09 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000017', '0a000000-0000-4000-8000-000000000001', 'debit', -27, 'mesh_job', '2026-11-09 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000018', '0a000000-0000-4000-8000-000000000001', 'refund', 28, 'job_failed_refund', '2026-11-10 00:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000019', '0a000000-0000-4000-8000-000000000001', 'debit', -29, 'repair', '2026-11-10 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000020', '0a000000-0000-4000-8000-000000000001', 'grant', 1000, 'signup_grant', '2026-11-11 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000021', '0a000000-0000-4000-8000-000000000001', 'debit', -31, 'mesh_job', '2026-11-11 01:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000022', '0a000000-0000-4000-8000-000000000001', 'debit', -32, 'mesh_job', '2026-11-12 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000023', '0a000000-0000-4000-8000-000000000001', 'refund', 33, 'job_failed_refund', '2026-11-12 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000024', '0a000000-0000-4000-8000-000000000001', 'debit', -34, 'repair', '2026-11-13 00:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000025', '0a000000-0000-4000-8000-000000000001', 'grant', 1000, 'signup_grant', '2026-11-13 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000026', '0a000000-0000-4000-8000-000000000001', 'debit', -36, 'mesh_job', '2026-11-14 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000027', '0a000000-0000-4000-8000-000000000001', 'debit', -37, 'mesh_job', '2026-11-14 01:00:00.250000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000028', '0a000000-0000-4000-8000-000000000001', 'refund', 38, 'job_failed_refund', '2026-11-15 00:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000029', '0a000000-0000-4000-8000-000000000001', 'debit', -39, 'repair', '2026-11-15 01:00:00+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000098', '0a000000-0000-4000-8000-000000000001', 'debit', -5, '', '2026-11-03 00:00:00.500000+00', NULL, 0),
('0c1e0000-0000-4000-8000-000000000099', '0b000000-0000-4000-8000-000000000001', 'grant', 500, 'signup_grant', '2026-11-01 00:00:00+00', NULL, 0);
COMMIT;

-- api keys (rust port recordings): active, revoked and expired keys for org A; one for org B
BEGIN;
INSERT INTO api_keys (id, owner_id, organization_id, name, key_prefix, key_hash, plan, created_at, last_used_at, revoked_at, expires_at) VALUES
('0d0e0000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'CI pipeline', 'hx_live_AbCdEf123456', 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', '', '2026-10-01 09:00:00+00', '2026-11-20 10:30:00.125000+00', NULL, NULL),
('0d0e0000-0000-4000-8000-000000000002', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'old laptop', 'hx_live_ZyXwVu987654', 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', '', '2026-09-01 09:00:00+00', NULL, '2026-09-15 12:00:00+00', NULL),
('0d0e0000-0000-4000-8000-000000000003', 'recorder@example.com', '0a000000-0000-4000-8000-000000000001', '', 'hx_live_QwErTy000111', 'cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc', 'team', '2026-08-01 09:00:00+00', NULL, NULL, '2026-12-01 00:00:00+00'),
('0d0e0000-0000-4000-8000-000000000004', 'other@example.com', '0b000000-0000-4000-8000-000000000001', 'other key', 'hx_live_OtHeR0000001', 'dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd', '', '2026-10-05 09:00:00+00', NULL, NULL, NULL);
COMMIT;

-- billing (rust port recordings): org A on the team plan with a made-up billing customer; org B unsubscribed
BEGIN;
UPDATE organizations SET plan = 'team', subscription_status = 'active', current_period_end = '2027-01-15 00:00:00+00',
       stripe_customer_id = 'cus_recording_example', stripe_subscription_id = 'sub_recording_example'
 WHERE id = '0a000000-0000-4000-8000-000000000001';
COMMIT;

-- artifacts (rust port recordings): a succeeded org A run's deliverables, incl. a 900 MB bundle and the hidden viewer payload
BEGIN;
INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES
('0aa00000-0000-4000-8000-000000000001', '0a10b000-0000-4000-8000-000000000001', 'mesh', 'mesh', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000001/mesh.msh', 2048, NULL, '2026-11-02 10:00:00+00', '2026-11-02 10:00:00+00'),
('0aa00000-0000-4000-8000-000000000002', '0a10b000-0000-4000-8000-000000000001', 'mesh_bundle', 'bundle', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000001/Bracket mesh (FEA) "v2".zip', 900000000, NULL, '2026-11-02 10:00:01+00', '2026-11-02 10:00:01+00'),
('0aa00000-0000-4000-8000-000000000003', '0a10b000-0000-4000-8000-000000000001', 'viewer_data', 'viewer_data', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000001/viewer.json', 512, NULL, '2026-11-02 10:00:02+00', '2026-11-02 10:00:02+00'),
('0aa00000-0000-4000-8000-000000000004', '0a10b000-0000-4000-8000-000000000001', 'repair_report', 'repair', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000001/repair_report-ab12.json', 4096, NULL, '2026-11-02 10:00:03+00', '2026-11-02 10:00:03+00');
COMMIT;

-- mesh_versions (rust port recordings): s1's versions incl. a deleted one, a family set sharing one number, a name
-- spelled two ways, facts whose values differ only as int/float/bool or within isclose; one version on org B's part
BEGIN;
INSERT INTO mesh_versions (id, session_id, name, major, minor, build_id, build_number, follows_id, note, bundle_key, bundle,
                           key_numbers, settings, facts, family, study_id, proposal_id, created_by, created_at, deleted_at) VALUES
('v-wing-1-0', '0a5e0000-0000-4000-8000-000000000001', 'Wing', 1, 0, 'b1', 1, NULL, 'first cut',
 'versions/v-wing-1-0/Wing v1.0.zip', '{"files": ["mesh.msh", "settings.json"], "bytes": 123456}',
 '{"cells": "812 k"}', '{}',
 '{"base_size_mm": 4, "growth": 1.2, "cells": 812000, "worst_shape": 0.23, "layers": 1, "mesh_volume_mm3": 5000.5, "tags": [1, 2.0, {"a": true}]}',
 NULL, NULL, NULL, 'Recorder', '2026-11-03 09:00:00+00', NULL),
('v-wing-1-1', '0a5e0000-0000-4000-8000-000000000001', 'Wing', 1, 1, 'b2', 2, 'v-wing-1-0', '',
 NULL, '{}',
 '{}', '{}',
 '{"base_size_mm": 3.0, "growth": 1.2, "cells": 1000000.0000000001, "worst_shape": 0.23, "layers": true, "first_layer_mm": 0.05, "tags": [1.0, 2, {"a": 1}], "zeta_extra": "new"}',
 NULL, NULL, NULL, 'Recorder', '2026-11-04 09:00:00+00', NULL),
('v-wing-2-0', '0a5e0000-0000-4000-8000-000000000001', 'Wing', 2, 0, 'b3', 3, 'v-wing-1-1', 'withdrawn',
 'versions/v-wing-2-0/Wing v2.0.zip', '{"files": [], "bytes": 10}', '{}', '{}', '{"cells": 5}',
 NULL, NULL, NULL, 'Recorder', '2026-11-05 09:00:00+00', '2026-11-06 09:00:00+00'),
('v-wing-1-2', '0a5e0000-0000-4000-8000-000000000001', '  wing ', 1, 2, 'b4', 4, 'v-wing-1-1', 'spelled another way',
 'versions/v-wing-1-2/x.zip', '{"files": ["a"]}', '{"nodes": 12}', '{}',
 '{"base_size_mm": 3, "cells": 1000000, "nodes": 400000, "under_floor": 0}',
 NULL, NULL, NULL, '', '2026-11-07 09:00:00+00', NULL),
('v-wing-alt', '0a5e0000-0000-4000-8000-000000000001', 'Wing alt', 1, 0, 'b1', 1, NULL, 'same build as Wing v1.0',
 NULL, '{}', '{}', '{}', '{"cells": 812000}', NULL, NULL, NULL, 'Recorder', '2026-11-03 08:00:00+00', NULL),
('v-fam-c', '0a5e0000-0000-4000-8000-000000000001', 'Wing family', 1, 0, 'b5', 5, NULL, '',
 'versions/v-fam-c/f.zip', '{"bytes": 7}', '{}', '{}', '{"cells": 100000}',
 '{"role": "coarse", "ratio": 1.5}', 'st-1', NULL, 'Recorder', '2026-11-08 09:00:00+00', NULL),
('v-fam-m', '0a5e0000-0000-4000-8000-000000000001', 'Wing family', 1, 0, 'b6', 6, NULL, '',
 NULL, '{}', '{}', '{}', '{"cells": 337500}',
 '{"role": "medium", "ratio": 1.5}', 'st-1', NULL, 'Recorder', '2026-11-08 09:00:00+00', NULL),
('v-fam-f', '0a5e0000-0000-4000-8000-000000000001', 'Wing family', 1, 0, 'b7', 7, NULL, '',
 NULL, '{}', '{}', '{}', '{"cells": 1139062}',
 '{"role": "fine", "ratio": 1.5}', 'st-1', NULL, 'Recorder', '2026-11-08 09:00:00+00', NULL),
('v-odd/name', '0a5e0000-0000-4000-8000-000000000001', 'Front: (A) "wing"/é', 3, 10, NULL, 8, NULL, 'odd name',
 'versions/v-odd/Front.zip', '{"files": ["m"], "bytes": 99}', '{}', '{}', '{}',
 NULL, NULL, NULL, 'Recorder', '2026-11-09 09:00:00+00', NULL),
('v-dots', '0a5e0000-0000-4000-8000-000000000002', ' ..', 0, 0, NULL, 1, NULL, '',
 'versions/v-dots/d.zip', '{}', '{}', '{}', '{}',
 NULL, NULL, NULL, 'Recorder', '2026-11-09 10:00:00+00', NULL),
('v-other-org', '0b5e0000-0000-4000-8000-000000000001', 'Theirs', 1, 0, NULL, 1, NULL, '',
 'versions/v-other-org/t.zip', '{"bytes": 1}', '{}', '{}', '{"cells": 1}',
 NULL, NULL, NULL, 'Other', '2026-11-09 11:00:00+00', NULL),
('v-other-follow', '0b5e0000-0000-4000-8000-000000000001', 'Wing', 1, 3, NULL, 2, 'v-wing-1-0', '',
 NULL, '{}', '{}', '{}', '{}',
 NULL, NULL, NULL, 'Other', '2026-11-09 12:00:00+00', NULL);
COMMIT;

-- account export (rust port recordings): unit readings whose floats Python and serde write differently, a repair
-- job (an enum column), and s1's attached files incl. ids the export leaves out and an empty `at`
BEGIN;
INSERT INTO geometry_interpretations (id, owner_id, geometry_source_id, unit, scale_to_metres, basis, evidence, created_at, organization_id) VALUES
('0a61e000-0000-4000-8000-000000000001', 'recorder-user', '0a90e000-0000-4000-8000-000000000001', 'mm', 0.001, 'header', 'STEP header says MILLI METRE', '2026-03-05 10:00:00.5+00', '0a000000-0000-4000-8000-000000000001'),
('0a61e000-0000-4000-8000-000000000002', 'recorder-user', '0a90e000-0000-4000-8000-000000000001', 'um', 1e-05, 'user', 'told in the chat', '2026-03-05 10:00:01+00', '0a000000-0000-4000-8000-000000000001'),
('0a61e000-0000-4000-8000-000000000003', 'recorder-user', '0a90e000-0000-4000-8000-000000000001', 'm', 1000000000000000.0, 'guess', 'size heuristic', '2026-03-05 10:00:02+00', '0a000000-0000-4000-8000-000000000001');
INSERT INTO cad_repair_jobs (id, owner_id, organization_id, geometry_source_id, geometry_interpretation_id, simulation_job_id, status,
                             target_engine, service_priority, customer_intent, current_strategy, repair_status, blocked_reason,
                             created_at, updated_at, assigned_operator, assigned_at) VALUES
('0ac7e000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 '0a61e000-0000-4000-8000-000000000001', NULL, 'received', 'gmsh', 2, 'make it mesh', 'auto', 'pending', NULL,
 '2026-03-05 11:00:00+00', '2026-03-05 11:00:00.000001+00', NULL, NULL);
UPDATE chat_sessions SET attachments = '{
  "0123456789abcdef": {"kind": "pdf", "name": "spec.pdf", "mime": "application/pdf", "bytes": 1200, "pages": 3, "chars": null,
                       "object_key": "sessions/s1/0123456789abcdef/file", "sha256": "00", "at": "2026-03-05T10:00:00+00:00"},
  "fedcba9876543210": {"kind": "text", "name": "notes é.txt", "mime": "text/plain", "bytes": 10, "chars": 10, "cut": false, "at": ""},
  "0123456789ABCDEF": {"kind": "pdf", "name": "upper.pdf"},
  "abc": {"kind": "pdf", "name": "short.pdf"},
  "1111222233334444": "not an entry"
}' WHERE id = '0a5e0000-0000-4000-8000-000000000001';
COMMIT;

-- admin repair queue (rust port recordings): jobs across tenants and states, a priority/created_at tie broken by id,
-- delivered jobs for the mean time to delivery, attempts and decisions to count
BEGIN;
INSERT INTO cad_repair_jobs (id, owner_id, organization_id, geometry_source_id, geometry_interpretation_id, simulation_job_id, status,
                             target_engine, service_priority, customer_intent, current_strategy, repair_status, blocked_reason,
                             created_at, updated_at, assigned_operator, assigned_at) VALUES
('0ac7e000-0000-4000-8000-000000000002', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 NULL, '0a10b000-0000-4000-8000-000000000001', 'delivered', 'gmsh', 1, NULL, 'repair', 'repaired', NULL,
 '2026-03-06 09:00:00+00', '2026-03-06 10:00:00.5+00', 'ops-ana', '2026-03-06 09:05:00+00'),
('0ac7e000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 NULL, NULL, 'repair_delivered', 'gmsh', 1, NULL, 'repair', 'repaired', NULL,
 '2026-03-06 09:00:00+00', '2026-03-06 09:20:00+00', NULL, NULL),
('0ac7e000-0000-4000-8000-000000000004', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 NULL, NULL, 'customer_blocked', 'cfmesh', 3, 'flow volume', 'manual', 'blocked', 'the file is a surface only',
 '2026-03-07 09:00:00+00', '2026-03-07 09:00:00+00', 'ops-ben', '2026-03-07 09:10:00+00'),
('0ac7e000-0000-4000-8000-000000000005', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 NULL, NULL, 'escalated', 'gmsh', 2, NULL, 'auto', 'pending', NULL,
 '2026-03-05 11:00:00+00', '2026-03-05 12:00:00+00', NULL, NULL);
INSERT INTO cad_repair_attempts (id, repair_job_id, attempt_no, mode, profile, tool_version, input_sha256, output_sha256, status, report, caps, measurements, started_at, ended_at, created_at) VALUES
('0ac8e000-0000-4000-8000-000000000001', '0ac7e000-0000-4000-8000-000000000002', 1, 'inspect', 'default', 'v1', 'aa', NULL, 'done', '{"defects": 2}', NULL, NULL, NULL, NULL, '2026-03-06 09:01:00+00'),
('0ac8e000-0000-4000-8000-000000000002', '0ac7e000-0000-4000-8000-000000000002', 2, 'repair', 'default', 'v1', 'aa', 'bb', 'done', '{"report": {"defects": [{"code": "wire_gap", "severity": "error"}, {"code": "small_face", "severity": "warning"}], "entities": [{"entity": "edge:4", "code": "wire_gap", "severity": "error", "region": "fillet", "message": "a gap of 0.05 mm", "measurements": {"gap_mm": 0.05}, "location": {"x": 1.0, "y": 2.5}}, {"entity": "face:9", "code": "small_face", "severity": "warning", "measurements": {"area_mm2": 1e-05}}]}}', NULL, NULL, NULL, NULL, '2026-03-06 09:10:00+00'),
('0ac8e000-0000-4000-8000-000000000003', '0ac7e000-0000-4000-8000-000000000004', 1, 'inspect', 'default', 'v1', 'cc', NULL, 'failed', NULL, NULL, NULL, NULL, NULL, '2026-03-07 09:01:00+00');
INSERT INTO cad_repair_decisions (id, repair_job_id, decision, from_status, actor, reason, notes, created_at) VALUES
('0ac9e000-0000-4000-8000-000000000001', '0ac7e000-0000-4000-8000-000000000002', 'repair', 'awaiting_strategy', 'ops-ana', NULL, NULL, '2026-03-06 09:05:00+00'),
('0ac9e000-0000-4000-8000-000000000002', '0ac7e000-0000-4000-8000-000000000002', 'retry', 'repair_review', 'ops-ana', 'one more', NULL, '2026-03-06 09:30:00+00'),
('0ac9e000-0000-4000-8000-000000000003', '0ac7e000-0000-4000-8000-000000000004', 'block', 'awaiting_strategy', 'ops-ben', 'surface only', 'asked for a solid', '2026-03-07 09:10:00+00');
COMMIT;

-- the why record (rust port recordings): j1's terminal capture record carries one, j2's carries none; j1 also has an
-- older record that the newest (by seq) supersedes
BEGIN;
INSERT INTO capture_operations (id, seq, owner_id, job_id, execution_generation, op_key, record_type, name, kind, attempt,
                                payload, payload_sha256, conflicted, conflict_evidence, created_at, organization_id) VALUES
('0ac0e000-0000-4000-8000-000000000001', 901, 'recorder-user', '0a10b000-0000-4000-8000-000000000001', 0, 'k1', 'terminal',
 'final_result_built', 'record', 1, '{"agent_model_configs": {"reproducibility": {"why": {"rules_version": "old"}}}}', '00', false, NULL,
 '2026-03-05 10:19:00+00', '0a000000-0000-4000-8000-000000000001'),
('0ac0e000-0000-4000-8000-000000000002', 902, 'recorder-user', '0a10b000-0000-4000-8000-000000000001', 0, 'k2', 'terminal',
 'final_result_built', 'record', 1, '{"agent_model_configs": {"reproducibility": {"why": {"rules_version": 3, "decisions": [
   {"stage": "engine_pick", "decided": "engine", "value": "gmsh", "rule": "ENG-4", "words": "a solid part for FEA"},
   {"stage": "delivered", "value": 1, "rule": "DEL-1", "words": ""}, "not a decision",
   {"decided": "switch", "value": 2.5e-05, "rule": null}]}}}}', '00', false, NULL,
 '2026-03-05 10:20:00.125+00', '0a000000-0000-4000-8000-000000000001'),
('0ac0e000-0000-4000-8000-000000000003', 903, 'recorder-user', '0a10b000-0000-4000-8000-000000000002', 0, 'k3', 'terminal',
 'final_result_built', 'record', 1, '{"agent_model_configs": {"reproducibility": {}}}', '00', false, NULL,
 '2026-03-05 11:40:00+00', '0a000000-0000-4000-8000-000000000001');
COMMIT;

-- repair reports (rust port recordings): j2 has an investigation trace with a transcript, j3 one under detail with an
-- unreadable transcript key, j7's report is not JSON, j4's report object is missing from the store
BEGIN;
INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES
('0aa00000-0000-4000-8000-000000000021', '0a10b000-0000-4000-8000-000000000002', 'repair_report', 'repair_report', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000002/repair_report.json', 900, NULL, '2026-03-05 11:41:00+00', '2026-03-05 11:41:00+00'),
('0aa00000-0000-4000-8000-000000000031', '0a10b000-0000-4000-8000-000000000003', 'repair_report', 'repair_report', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000003/repair_report.json', 300, NULL, '2026-03-06 09:31:00+00', '2026-03-06 09:31:00+00'),
('0aa00000-0000-4000-8000-000000000071', '0a10b000-0000-4000-8000-000000000007', 'repair_report', 'repair_report', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000007/repair_report.json', 9, NULL, '2026-03-08 12:46:00+00', '2026-03-08 12:46:00+00'),
('0aa00000-0000-4000-8000-000000000041', '0a10b000-0000-4000-8000-000000000004', 'repair_report', 'repair_report', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000004/repair_report.json', 9, NULL, '2026-03-07 10:30:00+00', '2026-03-07 10:30:00+00');
COMMIT;

-- studies (rust port recordings): s1 has an ended family and a running study with rounds and workers; org B has one
BEGIN;
INSERT INTO studies (id, session_id, owner_id, organization_id, kind, name, status, aim, limits, vary, worker_mode, plan,
                     budget_builds, used_builds, estimate, card_numbers, best, user_cells, ended_hook, started_at, ended_at, created_at, updated_at) VALUES
('st-1', '0a5e0000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'family', 'Wing family', 'ended',
 NULL, '[]', '[]', 'as_set', '', 3, 3, NULL, '["cells"]', NULL, NULL, true, '2026-11-08 08:00:00+00', '2026-11-08 09:00:00+00',
 '2026-11-08 07:59:00+00', '2026-11-08 09:00:00+00'),
('st-2', '0a5e0000-0000-4000-8000-000000000001', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'study', '', 'running',
 '{"field": "worst_shape", "better": "high", "tolerance": 0.05}', '[{"field": "cells", "op": "<=", "value": 2000000}]',
 '[{"field": "base_size_mm", "from": 4, "to": 1.5}]', 'fix', 'Shrink the base size until the worst shape stops improving.',
 6, 2, '{"seconds": 1500.5, "at_once": 2, "basis": "history"}', '["cells", "worst_shape"]',
 '{"build": 3, "value": 0.41, "why": "highest worst shape"}', 2000000, false, '2026-11-09 08:00:00+00', NULL,
 '2026-11-09 07:59:00+00', '2026-11-09 08:30:00+00'),
('st-3', '0b5e0000-0000-4000-8000-000000000001', 'other@example.com', '0b000000-0000-4000-8000-000000000001', 'study', 'Theirs', 'waiting_proceed',
 NULL, '[]', '[]', 'free', '', 2, 0, NULL, '[]', NULL, NULL, false, NULL, NULL, '2026-11-09 09:00:00+00', '2026-11-09 09:00:00+00');
INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, created_at, updated_at) VALUES
('0a5d0000-0000-4000-8000-000000000001', 'st-2', 1, 'first spread', '[
  {"build": 3, "state": "done", "doing": "", "step": 5, "of": 5, "status": "passed", "numbers": {"cells": 812000, "worst_shape": 0.41}, "since": "2026-11-09T08:10:00Z", "brief": {"x": 1}, "dispatched": true},
  {"build": 4, "state": "working", "doing": "meshing the surface", "step": 2, "of": 5, "status": null, "numbers": {}, "since": "2026-11-09T08:20:00Z"},
  {"build": null, "state": "", "doing": null}]', true, '2026-11-09 08:00:00+00', '2026-11-09 08:20:00+00'),
('0a5d0000-0000-4000-8000-000000000002', 'st-2', 2, '', '[]', false, '2026-11-09 08:25:00+00', '2026-11-09 08:25:00+00');
COMMIT;

-- meshing standards (rust port recordings): org A's is saved unread (its words not read yet), org B's was read
BEGIN;
INSERT INTO organization_meshing_standards (organization_id, text, reading, updated_by, updated_at, shell_elements, shell_elements_set) VALUES
('0a000000-0000-4000-8000-000000000001', E'  Global size 10 mm.\n', NULL, 'recorder@example.com', '2026-11-10 09:00:00.5+00', 'Triangles ', false),
('0b000000-0000-4000-8000-000000000001', 'Aspect ratio under 4.', '{"arguments": "{\"rows\": []}", "key": "k1"}', '', '2026-11-10 10:00:00+00', 'quads', true);
COMMIT;

-- job status (rust port recordings): j4 restarted by the reaper, j8 a second look's rebuild of j1, j11 cancelled with
-- an artifact a worker stored before the cancel committed
BEGIN;
UPDATE simulation_jobs SET pipeline_dispatch_state = 'rerun_worker_lost' WHERE id = '0a10b000-0000-4000-8000-000000000004';
UPDATE simulation_jobs SET dispatch_payload = dispatch_payload || '{"user_dispute": {"mode": "rebuild", "of_job_id": "0a10b000-0000-4000-8000-000000000001"}, "repair_goal": {"goal": "standalone", "auto_accept_repairs": true}}'
 WHERE id = '0a10b000-0000-4000-8000-000000000008';
INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, ended_at,
                             current_attempt, workspace_purged, failed_reason, geometry_source_id,
                             dispatch_payload, final_result, pipeline_backend, dispute_operation_key, cancel_reason) VALUES
('0a10b000-0000-4000-8000-000000000011', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'cancelled',
 '2026-03-10 09:00:00+00', '2026-03-10 09:05:00.5+00', '2026-03-10 09:01:00+00', '2026-03-10 09:05:00+00', 1, false, NULL,
 '0a90e000-0000-4000-8000-000000000001', '{"purpose": "structural"}', NULL, 'celery', NULL, 'wrong file');
INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES
('0aa00000-0000-4000-8000-000000000111', '0a10b000-0000-4000-8000-000000000011', 'mesh', 'mesh', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000011/mesh.msh', 64, NULL, '2026-03-10 09:04:00+00', '2026-03-10 09:04:00+00');
COMMIT;

-- stored payload reads (rust port recordings): repair views for j2 (valid), j3 (not JSON), j6 (not a dict); j6's record
-- carries a repair that ran
BEGIN;
INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES
('0aa00000-0000-4000-8000-000000000022', '0a10b000-0000-4000-8000-000000000002', 'repair_viewer', 'repair_viewer', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000002/repair_viewer.json', 100, NULL, '2026-03-05 11:42:00+00', '2026-03-05 11:42:00+00'),
('0aa00000-0000-4000-8000-000000000032', '0a10b000-0000-4000-8000-000000000003', 'repair_viewer', 'repair_viewer', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000003/repair_viewer.json', 9, NULL, '2026-03-06 09:32:00+00', '2026-03-06 09:32:00+00'),
('0aa00000-0000-4000-8000-000000000062', '0a10b000-0000-4000-8000-000000000006', 'repair_viewer', 'repair_viewer', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000006/repair_viewer.json', 6, NULL, '2026-03-08 10:26:00+00', '2026-03-08 10:26:00+00');
UPDATE simulation_jobs SET final_result = final_result || '{"repair": {"choice": "meshing", "ran": true, "outcome": "repaired", "max_change_mm": 0.05, "problems": []}}'
 WHERE id = '0a10b000-0000-4000-8000-000000000006';
COMMIT;

-- the section view (rust port recordings): j1 stored one (gzipped bytes in the store)
BEGIN;
INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES
('0aa00000-0000-4000-8000-000000000005', '0a10b000-0000-4000-8000-000000000001', 'viewer_data', 'viewer_section', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000001/viewer_section.bin.gz', 300, NULL, '2026-11-02 10:00:04+00', '2026-11-02 10:00:04+00');
COMMIT;

-- the sign-off report (rust port recordings): j1 stored one with a Nastran table (and a byte that is not utf-8)
BEGIN;
INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES
('0aa00000-0000-4000-8000-000000000006', '0a10b000-0000-4000-8000-000000000001', 'signoff_report', 'signoff_report', 1, 0, 'jobs/0a10b000-0000-4000-8000-000000000001/signoff_report.html', 300, NULL, '2026-11-02 10:00:05+00', '2026-11-02 10:00:05+00');
COMMIT;

-- admin repair decisions (rust port recordings): a delivery decision needs what it claims to deliver.
-- 6 mesh_review with no mesh run, 7 repair_review with attempts that produced nothing, 8 repair_review
-- with produced geometry, 9 mesh_review with its mesh run
BEGIN;
INSERT INTO cad_repair_jobs (id, owner_id, organization_id, geometry_source_id, geometry_interpretation_id, simulation_job_id, status,
                             target_engine, service_priority, customer_intent, current_strategy, repair_status, blocked_reason,
                             created_at, updated_at, assigned_operator, assigned_at) VALUES
('0ac7e000-0000-4000-8000-000000000006', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 NULL, NULL, 'mesh_review', 'gmsh', 2, NULL, 'mesh_ready', 'repaired', NULL,
 '2026-03-08 09:00:00+00', '2026-03-08 09:00:00+00', NULL, NULL),
('0ac7e000-0000-4000-8000-000000000007', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 NULL, NULL, 'repair_review', 'gmsh', 2, NULL, 'conservative', 'pending', NULL,
 '2026-03-08 09:00:00+00', '2026-03-08 09:00:00+00', 'ops-ana', '2026-03-08 09:01:00+00'),
('0ac7e000-0000-4000-8000-000000000008', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 NULL, NULL, 'repair_review', 'gmsh', 2, NULL, 'conservative', 'repaired', 'old reason',
 '2026-03-08 09:00:00+00', '2026-03-08 09:00:00+00', NULL, NULL),
('0ac7e000-0000-4000-8000-000000000009', 'recorder-user', '0a000000-0000-4000-8000-000000000001', '0a90e000-0000-4000-8000-000000000001',
 NULL, '0a10b000-0000-4000-8000-000000000002', 'mesh_review', 'gmsh', 2, NULL, 'mesh_ready', 'repaired', NULL,
 '2026-03-08 09:00:00+00', '2026-03-08 09:00:00+00', NULL, NULL);
INSERT INTO cad_repair_attempts (id, repair_job_id, attempt_no, mode, profile, tool_version, input_sha256, output_sha256, status, report, caps, measurements, started_at, ended_at, created_at) VALUES
('0ac8e000-0000-4000-8000-000000000011', '0ac7e000-0000-4000-8000-000000000007', 1, 'repair', 'default', 'v1', 'aa', NULL, 'failed', NULL, NULL, NULL, NULL, NULL, '2026-03-08 09:02:00+00'),
('0ac8e000-0000-4000-8000-000000000012', '0ac7e000-0000-4000-8000-000000000007', 2, 'repair', 'default', 'v1', 'aa', '', 'failed', NULL, NULL, NULL, NULL, NULL, '2026-03-08 09:03:00+00'),
('0ac8e000-0000-4000-8000-000000000013', '0ac7e000-0000-4000-8000-000000000008', 1, 'repair', 'default', 'v1', 'aa', 'dd', 'done', NULL, NULL, NULL, NULL, NULL, '2026-03-08 09:02:00+00');
COMMIT;

-- per-defect repair review (rust port: GET /simulation/{job_id}/review). j1 delivered: its offered items (no park)
-- are served even though an earlier cycle parked; j7 failed with an open park: closed; j12 parked: open, its
-- latest park the newer of two; j6 has none
BEGIN;
INSERT INTO simulation_jobs
SELECT (jsonb_populate_record(NULL::simulation_jobs, to_jsonb(j) || '{"id": "0a10b000-0000-4000-8000-000000000012",
        "status": "pending_review", "dispatch_payload": {"session_id": "0a5e0000-0000-4000-8000-000000000001"},
        "final_result": {"review_truncated": "3"}}'::jsonb)).*
  FROM simulation_jobs j WHERE j.id = '0a10b000-0000-4000-8000-000000000001';
INSERT INTO repair_review_parks (id, job_id, created_at, status, closed_at, closed_by, kept_operations, source_sha256, geometry_session_id) VALUES
('0aa40000-0000-4000-8000-000000000001', '0a10b000-0000-4000-8000-000000000001', '2026-03-05 10:00:00+00', 'closed', '2026-03-05 10:05:00+00', 'run', '[]', 'aa', 'geo-j1'),
('0aa40000-0000-4000-8000-000000000007', '0a10b000-0000-4000-8000-000000000007', '2026-03-05 10:00:00+00', 'open', NULL, NULL, '[]', 'bb', 'geo-j7'),
('0aa40000-0000-4000-8000-000000000012', '0a10b000-0000-4000-8000-000000000012', '2026-03-05 09:00:00+00', 'closed', '2026-03-05 09:30:00+00', 'run', '[]', 'cc', 'geo-old'),
('0aa40000-0000-4000-8000-000000000013', '0a10b000-0000-4000-8000-000000000012', '2026-03-05 10:00:00+00', 'open', NULL, NULL, '[]', 'cc', 'geo-j12');
INSERT INTO repair_review_items (id, park_id, job_id, group_key, defect_code, severity, entity_type, entity_index, fingerprint, measurements, message, origin, pairing_key, proposal, camera, state, decision, decided_at, decision_history) VALUES
('0aa50000-0000-4000-8000-000000000001', NULL, '0a10b000-0000-4000-8000-000000000001', 'small_face', 'small_face', 'warning', 'face', 9, 'f9', '{"area_mm2": 1e-05}', 'a face of 0.00001 mm²', 'triage', '', NULL, '{}', 'open', NULL, NULL, NULL),
('0aa50000-0000-4000-8000-000000000002', NULL, '0a10b000-0000-4000-8000-000000000001', 'small_face', 'small_face', 'warning', 'face', 3, 'f3', '[]', 'é small', 'triage', '', '{"op": ""}', '{"eye": [0.5, 1e16]}', 'accepted', '{"action": "accept"}', '2026-03-05 10:00:00.5+00', '[]'),
('0aa50000-0000-4000-8000-000000000003', NULL, '0a10b000-0000-4000-8000-000000000001', 'small_face', 'small_face', 'warning', 'face', 4, 'f4', '{}', 'third', 'triage', '', '{"op": 7}', '{}', 'left', NULL, '2026-03-05 10:01:00+00', '[{"action": "leave"}]'),
('0aa50000-0000-4000-8000-000000000004', NULL, '0a10b000-0000-4000-8000-000000000001', 'wire_gap', 'wire_gap', 'error', 'edge', 2, 'e2', '{"gap_mm": 0.05}', 'a gap', 'triage', 'pair-1', '{"op": "close_gap", "mm": 1e-05}', '{}', 'open', NULL, NULL, NULL),
('0aa50000-0000-4000-8000-000000000005', '0aa40000-0000-4000-8000-000000000001', '0a10b000-0000-4000-8000-000000000001', 'parked', 'parked', 'fatal', 'edge', 1, 'p1', '{}', 'from the closed park', 'triage', '', NULL, '{}', 'open', NULL, NULL, NULL),
('0aa50000-0000-4000-8000-000000000006', '0aa40000-0000-4000-8000-000000000007', '0a10b000-0000-4000-8000-000000000007', 'zz', 'sliver', 'info', 'face', 1, 's1', '{}', 'sliver', 'triage', '', '{"op": "drop"}', '{}', 'open', NULL, NULL, NULL),
('0aa50000-0000-4000-8000-000000000007', '0aa40000-0000-4000-8000-000000000013', '0a10b000-0000-4000-8000-000000000012', 'b_group', 'notch', 'warning', 'face', 1, 'n1', '{}', 'notch', 'triage', '', NULL, '{}', 'open', NULL, NULL, NULL),
('0aa50000-0000-4000-8000-000000000008', '0aa40000-0000-4000-8000-000000000013', '0a10b000-0000-4000-8000-000000000012', 'a_group', 'notch', 'warning', 'face', 2, 'n2', '{}', 'notch', 'triage', '', NULL, '{}', 'open', NULL, NULL, NULL),
('0aa50000-0000-4000-8000-000000000009', '0aa40000-0000-4000-8000-000000000012', '0a10b000-0000-4000-8000-000000000012', 'old', 'notch', 'error', 'face', 1, 'o1', '{}', 'old park', 'triage', '', NULL, '{}', 'open', NULL, NULL, NULL);
COMMIT;

-- s3's builds 4 to 9 (rust port recordings): a family with a rebuilt level and an added mesh, a study, and a study id no
-- record has (application/build_slots places the first two)
BEGIN;
INSERT INTO studies (id, session_id, owner_id, organization_id, kind, name, status, aim, limits, vary, worker_mode, plan,
                     budget_builds, used_builds, estimate, card_numbers, best, user_cells, ended_hook, started_at, ended_at, created_at, updated_at) VALUES
('st-4', '0a5e0000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'family', 'Duct family', 'ended',
 NULL, '[]', '[]', 'as_set', '', 4, 3, NULL, '[]', NULL, NULL, true, '2026-11-10 08:00:00+00', '2026-11-10 09:00:00+00',
 '2026-11-10 07:59:00+00', '2026-11-10 09:00:00+00'),
('st-5', '0a5e0000-0000-4000-8000-000000000003', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'study', 'Sweep', 'ended',
 NULL, '[]', '[]', 'fix', '', 2, 2, NULL, '[]', NULL, NULL, true, '2026-11-11 08:00:00+00', '2026-11-11 09:00:00+00',
 '2026-11-11 07:59:00+00', '2026-11-11 09:00:00+00');
INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, created_at, updated_at) VALUES
('0a5d0000-0000-4000-8000-000000000003', 'st-4', 1, 'the levels', '[]', true, '2026-11-10 08:00:00+00', '2026-11-10 08:00:00+00'),
('0a5d0000-0000-4000-8000-000000000004', 'st-4', 2, 'The coarse step was under 1.3.', '[]', true, '2026-11-10 08:30:00+00', '2026-11-10 08:30:00+00');
INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, status, engine, started_by, study_id, round, worker_mode, summary, final, created_at, updated_at)
SELECT ('0a8b0000-0000-4000-8000-00000000003' || n)::uuid, '0a5e0000-0000-4000-8000-000000000003', 'recorder-user',
       '0a000000-0000-4000-8000-000000000001', n, 'not_delivered', 'gmsh', 'opus', sid, rnd, 'as_set', 'Not delivered.', true,
       '2026-11-10 08:00:00+00', '2026-11-10 08:00:00+00'
  FROM (VALUES (4, 'st-4', 1), (5, 'st-4', 1), (6, 'st-4', 2), (7, 'st-5', 1), (8, 'st-5', 2), (9, 'st-gone', 1)) AS b(n, sid, rnd);
-- what the plots draw: settings and measures, checks passed, failed and not measured, the same settings built twice
UPDATE part_builds AS b SET status = v.status, facts = v.facts::jsonb, checks = v.checks::jsonb
  FROM (VALUES
    (4, 'passed', '{"base_size_mm": 4, "growth": 1.2, "cells": 812345, "worst_shape": 0.41, "seconds": 65.5, "my_own_fact": 3}',
     '[{"name": "Worst shape", "field": "worst_shape", "op": ">=", "limit": 0.1, "value": 0.41, "result": "passed"}, {"name": "Cells", "field": "cells", "op": "<=", "limit": 2500000, "value": 812345, "result": "passed"}]'),
    (5, 'concerns', '{"base_size_mm": 4, "growth": 1.2, "cells": 1500000.0, "worst_shape": 0.05, "volume_mesher": "hxt"}',
     '[{"name": "Worst shape", "field": "worst_shape", "op": ">=", "limit": 0.1, "value": 0.05, "result": "failed"}, {"name": "Layers", "field": "layers_built", "op": ">=", "limit": 12345, "value": null, "result": "not_measured"}]'),
    (6, 'not_reviewed', '{"base_size_mm": 2.5, "cells": 20000000, "worst_shape": 0.33, "growth": 1.1}', '[]'),
    (7, 'passed', '{"base_size_mm": 2.5, "cells": 19000000, "worst_shape": 0.30, "growth": 1.1}',
     '[{"name": "Worst shape", "field": "worst_shape", "op": ">=", "limit": 0.125, "value": 0.30, "result": "passed"}]'))
    AS v(n, status, facts, checks)
 WHERE b.session_id = '0a5e0000-0000-4000-8000-000000000003' AND b.number = v.n;
INSERT INTO version_proposals (id, session_id, kind, status, study_id, payload, created_at, updated_at) VALUES
('vp-f1', '0a5e0000-0000-4000-8000-000000000003', 'family', 'skipped', 'st-4', '{"plan": [{"role": "wrong", "build": 4}]}', '2026-11-10 07:58:00+00', '2026-11-10 07:58:00+00'),
('vp-f2', '0a5e0000-0000-4000-8000-000000000003', 'family', 'done', 'st-4',
 '{"plan": [{"role": "coarse", "build": 6, "earlier": [4]}, {"role": "medium", "build": 5}, {"role": "extra fine", "build": null}]}',
 '2026-11-10 07:59:00+00', '2026-11-10 09:00:00+00');
COMMIT;
