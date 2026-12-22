#!/usr/bin/env bash
# Reset the local recording stack to an empty, migrated state before each server start
# (`app record --db-reset`): every table but alembic_version emptied, Redis flushed.
set -euo pipefail
PG=hexera-record-postgres-1
REDIS=hexera-record-redis-1
docker exec -i "$PG" psql -q -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline <<'SQL' >/dev/null
DO $$
DECLARE t text;
BEGIN
  SELECT string_agg(format('%I.%I', schemaname, tablename), ', ')
    INTO t FROM pg_tables
   WHERE schemaname = 'public' AND tablename <> 'alembic_version';
  IF t IS NOT NULL THEN EXECUTE 'TRUNCATE ' || t || ' RESTART IDENTITY CASCADE'; END IF;
END $$;
SQL
docker exec "$REDIS" redis-cli FLUSHALL >/dev/null
# Seed the made-up tenant data the recordings read (rust/tools/seed.sql).
docker exec -i "$PG" psql -q -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline < "$(dirname "$0")/seed.sql" >/dev/null
# Seed the run log of job j1 (adapters/run_log/redis.py: one list per job, each record led by its seq; the seq key
# holds the last seq given, and the list is trimmed from its head, so seqs 1-2 are gone here). Made-up records.
J1=0a10b000-0000-4000-8000-000000000001
docker exec "$REDIS" redis-cli RPUSH "job:$J1:run_log" \
  '{"seq":3,"ts":"2026-03-05T10:01:00Z","job_id":"'"$J1"'","source":"job","event":"started","severity":"INFO","host":"vm-1","pid":7}' \
  '{"seq":4,"ts":"2026-03-05T10:02:00Z","job_id":"'"$J1"'","source":"crs","event":"round","severity":"INFO","round":1,"file_sha256":"aa11","file_name":"Bracket.step","ratio":0.25}' \
  'not json' \
  '{"seq":5,"ts":"2026-03-05T10:03:00Z","job_id":"'"$J1"'","source":"crs","event":"op","severity":"ERROR","file_sha256":"aa11","file_name":"other.step","wall_s":1e-05}' \
  '{"seq":6,"ts":"2026-03-05T10:04:00Z","job_id":"'"$J1"'","source":"mesh","event":"ended","severity":"CRITICAL","file_sha256":"bb22","cells":1000000000000000.0}' \
  '{"seq":7,"ts":"2026-03-05T10:05:00Z","job_id":"'"$J1"'","source":"node","event":"done","severity":"INFO","file_name":null,"note":"é ✓"}' >/dev/null
docker exec "$REDIS" redis-cli SET "job:$J1:run_log:seq" 7 >/dev/null
# Seed the object store: repair reports for the admin repair trace (made-up), each run's report under its job, and the
# investigation transcript one of them points at. Written with minio-py, as the API writes objects.
"$(dirname "$0")/../../.venv/bin/python" -I - <<'PY'
import base64, io, json, os, struct
from minio import Minio
c = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
          secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
bucket = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
if not c.bucket_exists(bucket):
    c.make_bucket(bucket)
for prefix in ("traces/", "jobs/0a10b000-0000-4000-8000-000000000002/", "jobs/0a10b000-0000-4000-8000-000000000003/",
               "jobs/0a10b000-0000-4000-8000-000000000007/"):
    for o in c.list_objects(bucket, prefix=prefix, recursive=True):
        c.remove_object(bucket, o.object_name)
# the grids and counts a read makes and keeps, and the marks of the views asked for
for prefix in ("jobs/", "studies/"):
    for o in list(c.list_objects(bucket, prefix=prefix, recursive=True)):
        if o.object_name.endswith(("/viewer_grid.json", "/viewer_spreads.json", "/viewer_data.asked.json")):
            c.remove_object(bucket, o.object_name)
def put(key, data):
    c.put_object(bucket, key, io.BytesIO(data), len(data), content_type="application/json")
trace = {"outcomes": [{"region": "fillet-3", "ended": "concluded", "package": None}, {"region": "hole-1", "ended": "budget"}],
         "truncated": True, "transcript": {"object_key": "traces/j2/transcript.jsonl", "lines": 4}}
put("jobs/0a10b000-0000-4000-8000-000000000002/repair_report.json", json.dumps({
    "repair_attempt": {"measurements": {"investigation_trace": trace, "wall_s": 1e-05}},
    "repair_handback": {"report": {"investigation_trace": {"outcomes": "ab", "transcript": {"object_key": "traces/missing.jsonl"}}}}}).encode())
put("traces/j2/transcript.jsonl", "\n".join([json.dumps({"turn": 1, "said": "look"}), "not json", "42",
    json.dumps({"turn": 2, "said": "édit\u2028next"}), "", json.dumps({"turn": 3})]).encode() + b"\r\n" + b'{"turn": 4}\x85{"turn": 5}')
put("jobs/0a10b000-0000-4000-8000-000000000003/repair_report.json", json.dumps({
    "repair_attempt": {"detail": {"measurements": {"investigation_trace": {"outcomes": [], "transcript": {"object_key": 5}}}}}}).encode())
put("jobs/0a10b000-0000-4000-8000-000000000007/repair_report.json", b"{not json")
put("jobs/0a10b000-0000-4000-8000-000000000001/viewer.json", json.dumps({
    "engine": "snappy", "mesh_available": True,
    "surface": {"kind": "polymesh", "job_id": "from the payload", "points": [0.0, 1e-05, 2.5, 1e16, 1000000000000000.0],
                "patches": [{"name": "inlet", "points_b64": "AAAAAAAAAAAAAAAAAACAPwAAAAAAAAAAAACAPwAAgD8AAAAAAAAAAAAAgD8AAAAA", "polys_b64": "BAAAAAAAAAABAAAAAgAAAAMAAAA="}, {"name": "wall", "positions_b64": "AAAAAAAAAAAAAIA/AACAPwAAAAAAAIA/AAAAAAAAgD8AAIA/"}, {"name": "bad", "positions_b64": "AACAPwAAAEAAAEBAAACAQA=="}, "not a patch"], "quality_fields": {"patches": {"inlet": {"non_ortho_b64": "AACAPg=="}, "wall": {"skewness_b64": "AAAAPwAAQD8="}}, "metrics": {"non_ortho": {"limit": 70}, "skewness": {"limit": 4.5}}, "more_fields": {"aspect": {"patches": {"inlet": "AACAPw=="}}}},
                "place_index": {"a": 1}, "fields": {"quality": [0.25, 0.5]}},
    "review": {"verdict": "FAIL", "reasoning": "The $y^+$ estimate is high on the inlet: $k$-$\\omega$ needs $y^+ < 5$.",
               "axis_findings": [{"axis_key": "surface_staircasing_adequacy", "passed": False},
                                 {"axis_key": "no_such_axis", "passed": False}, {"axis_key": "x", "passed": True}]}}).encode())
# every seeded part's check folder, and the traces and stage views of the jobs the builds name, start empty: what a
# check wrote there (check_build_graph.sh, check_build_views.sh) must not reach the next check or a recording
for prefix in [f"sessions/0a5e0000-0000-4000-8000-00000000000{i}/geometry_check/" for i in range(1, 10)] + [
        "sessions/0b5e0000-0000-4000-8000-000000000001/geometry_check/",
        "jobs/0a10b000-0000-4000-8000-000000000001/stage_views/", "jobs/0a10b000-0000-4000-8000-000000000006/stage_views/",
        "jobs/0a10b000-0000-4000-8000-000000000001/build_trace.json", "jobs/0a10b000-0000-4000-8000-000000000006/build_trace.json"]:
    for o in c.list_objects(bucket, prefix=prefix, recursive=True):
        c.remove_object(bucket, o.object_name)
put("sessions/0a5e0000-0000-4000-8000-000000000001/geometry_check/confirmed.json", json.dumps({"up_axis": "+y"}).encode())
put("sessions/0a5e0000-0000-4000-8000-000000000002/geometry_check/scout.json", json.dumps({"proposal": {"up_axis": "-x"}}).encode())
# a picture Opus posted in part 1's chat (application/chat_pictures)
put("sessions/0a5e0000-0000-4000-8000-000000000001/chat_pictures/p-0123456789abcdef.png", b"\x89PNG\r\n\x1a\n a chat picture")
# the stage's stored check files (geometry routes): handed through byte for byte
G1 = "sessions/0a5e0000-0000-4000-8000-000000000001/geometry_check/"
put(G1 + "skin.json", b'{"faces": [1, 2],  "scale": 1e-05, "name": "\xc3\xa9l\xc3\xa9ment"}\n')
put(G1 + "edge_health.json", b'{"open": [], "branching": [[3, 4]], "loose": 0}')
# a study build's downloads as its worker keeps them (application/study_workers.keep_outputs), and a record that is no dict
put("studies/st-5/b7/outputs.json", json.dumps({"engine": "gmsh", "outputs": [
    {"artifact_type": "mesh_bundle", "logical_key": "bundle", "storage_key": "studies/st-5/b7/bundle.zip", "size_bytes": 1234567},
    {"artifact_type": "mesh", "logical_key": "export_nastran", "storage_key": "studies/st-5/b7/part \u00e9.bdf", "size_bytes": None},
    {"artifact_type": "viewer_data", "logical_key": "viewer_data", "storage_key": "studies/st-5/b7/v.json", "size_bytes": 5},
    {"artifact_type": "signoff_report", "storage_key": "studies/st-5/b7/signoff.html", "size_bytes": 10}, {"artifact_type": "mesh"}, "x"]}).encode())
put("studies/st-5/b8/outputs.json", b"[1, 2]")
# the views of study builds: one measured before its spreads were counted, one with its counts and grid kept, one whose
# remake failed and one still being made (marks dated ahead, so they stay recent); and a comparison's pictures
B64 = lambda *v: base64.b64encode(struct.pack(f"<{len(v)}f", *v)).decode()
put("studies/st-5/b7/viewer_data.json", json.dumps({"engine": "gmsh", "surface": {"kind": "polymesh", "mesh_units": "mm", "job_id": "x",
    "patches": [{"name": "body", "face_count": 3}, {"name": "tip \u00e9", "tri_count": 2}], "place_index": {"a": 1},
    "parts": [{"kind": "named_faces", "name": "Fix", "metadata": {"patches": ["tip \u00e9", "gone"]}}],
    "quality_fields": {"patches": {"body": {"count": 3, "size_b64": B64(0.5, 1.25, 4.0), "scaled_jacobian_b64": B64(0.9, 0.4, 0.05)}},
        "metrics": {"scaled_jacobian": {"limit": 0.1, "low": True, "spread": {"edges": [1.0, 0.5, 0.1, 0.0], "counts": [2, 5, 1], "past_counts": [0, 0, 1], "n": 8, "past": 1, "noun": "tetrahedron"}}},
        "workspace_metrics": {"size": {"max": 4.0}}}}}).encode())
put("studies/st-4/b4/viewer_spreads.json", json.dumps({"v": 1, "default": "size", "measures": [{"measure": "size", "bins": []}, {"measure": "warp", "bins": [1]}], "note": ""}).encode())
put("studies/st-4/b4/viewer_data.json", b'{"surface": null}')
put("studies/st-4/b4/viewer_grid.json", b'{"patches": [{"name": "inlet_1", "type": "inlet"}], "place_index": 5, "grid": {"thinned": true, "faces": 1, "spacing": 1e-05}}')
put("studies/st-4/b5/viewer_data.asked.json", b'{"at": 4102444800, "failed": "the kept mesh has no surface"}')
put("studies/st-4/b6/viewer_data.asked.json", b'{"at": 4102444800.5}')
PNG = b"\x89PNG\r\n\x1a\n"
put("jobs/0a10b000-0000-4000-8000-000000000001/compare/side-1.png", PNG + bytes(range(9)))
put("studies/st-5/b7/compare/b7_iso.png", PNG + b"study")
put("studies/st-5/b7/compare/empty.png", b"")
# an assembly whose stored Health payload still lists its own joins as places (s6), a single part with the same (s7),
# and one whose payload holds what strict JSON cannot (s8)
SPOTS = {"spots": [{"code": "bodies_overlap", "words": "parts pass into each other", "at_mm": [1.0, 2.5, -0.0]},
                   {"words": "parts pass into each other"}, {"code": "flat", "words": "Kanten\u2026 \u00e9"}], "counts": {"open": 1, "check_spots": 3}}
for n, solids, more in ((6, 4, {}), (7, 1, {}), (8, 2, {"worst": float("nan"), "n": 10 ** 22})):
    G = f"sessions/0a5e0000-0000-4000-8000-00000000000{n}/geometry_check/"
    put(G + "scout.json", json.dumps({"status": "ready", "facts": {"solids": solids, "source_format": "step", "validity": {"kind": "brep", "clean": False}}}).encode())
    put(G + "edge_health.json", json.dumps({**SPOTS, **more}).encode())
put(G1 + "shell/overlay.json", b'{"triangles": [[0.0, 1e-05, 2.5]], "walls_mm": [1.5], "open_edges": []}')
put(G1 + "parts/model.json", b'{"triangles": [0.5, 1.0e16], "parts": ["shaft"]}')
put(G1 + "parts/card_a.png", b"\x89PNG\r\n\x1a\n" + bytes(range(256)))
put(G1 + "parts/parts_iso.png", b"\x89PNG\r\n\x1a\nnot a card")
put("jobs/0a10b000-0000-4000-8000-000000000002/repair_viewer.json", json.dumps({"version": 2, "original": {"points": [1.5, 2e-06]},
    "repaired": None, "pins": [], "deviation": {"by_face": {"F1": 0.125}}}).encode())
put("jobs/0a10b000-0000-4000-8000-000000000003/repair_viewer.json", b"{not json")
import gzip
section = gzip.compress(bytes(range(200)) * 3, mtime=0)
c.put_object(bucket, "jobs/0a10b000-0000-4000-8000-000000000001/viewer_section.bin.gz", io.BytesIO(section), len(section),
             content_type="application/octet-stream")
put("jobs/0a10b000-0000-4000-8000-000000000006/repair_viewer.json", b"[1, 2]")
put("sessions/s1/0123456789abcdef/file", b"%PDF-1.4 a made-up spec")
put("jobs/0a10b000-0000-4000-8000-000000000001/signoff_report.html", (
    "<html><body><dl><dt>Checked against</dt><dd>The limits the run was judged with</dd></dl>"
    '<section class="pre" id="check-nastran"><table><tr><td>Aspect ratio</td><td>3.1 \u2264 5</td></tr></table></section>'
    "<p>caf\u00e9</p></body></html>").encode("utf-8") + b"\xff")
for o in c.list_objects(bucket, prefix="studies/st-2/", recursive=True):
    c.remove_object(bucket, o.object_name)
png = b"\x89PNG\r\n\x1a\n" + bytes(range(64))
c.put_object(bucket, "studies/st-2/b3/pictures/look.png", io.BytesIO(png), len(png), content_type="image/png")
PY
