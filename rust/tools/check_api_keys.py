"""Callers with an API key (`Authorization: Bearer hx_live_...`), Python alone against the Rust front door.

check_api_keys.sh runs this twice per profile, once against each server, each time from a freshly reset database:

  prepare            the made-up keys rows (known secrets, so both runs present the same keys) on top of seed.sql
  run PROFILE PORT LOG OUT
                     the profile's requests, then OUT.answers (status, the headers that matter, the body; ids and
                     times masked), OUT.rows (every table, times of the run masked), OUT.audit (the audit lines),
                     OUT.redis (the rate-limit counts per identity, and every other key's name and size)
  writes OUT before|after
                     OUT.writes: the rows each table had inserted, updated and deleted while the server ran

Profiles:
  mix     every request of rust/app-cases/http-inputs.jsonl that carries X-User-Id, sent with its owner's key in its
          place (and, in turn, the other valid keys of that owner), and every fourth one also with a refused key
          (revoked, expired, forged, malformed, wrong prefix, unknown prefix, empty bearer); keys minted, used,
          refused their own management (403) and revoked through the API
  gated   MESH_API_KEY and USER_TOKEN_SECRET set: the management cases and the first 240 of mix, with mix's later ones
          on the chat history, engineer poll, chat message, dispute and studies (a key needs neither header), 30 header callers without the signature (refused), and the credentials beyond ASCII
          (`credential_cases`, pen test C-08: compared as bytes, so a wrong credential, not a 500)
  text    MESH_API_KEY, USER_TOKEN_SECRET and ADMIN_API_KEY beyond ASCII (the admin key with a trailing \\x1f that
          str.strip strips): 120 console requests of http-inputs.jsonl, signed (their X-API-Key the setting's latin-1
          bytes), and the credentials beyond ASCII
  rawsecret  USER_TOKEN_SECRET not UTF-8 (`rawsecret_cases`): Python's 500 wherever it would make a signature
  signin  (in gated, text and limits) `signin_cases`: POST /auth/session with an empty token, the end user's address
          forwarded in `x-hexera-client-ip` with the service key (believed: its own bucket), with a wrong key or none,
          as a list, too long, blank, twice, with the key's raw UTF-8 bytes (believed on raw bytes; the gate refuses
          them), a refused body and a GET; in limits (no service key, RATE_LIMIT_AUTH_PER_MINUTE=3) over its own rate
  limits  RATE_LIMIT_PER_MINUTE=5: the transport limiter's 429 and the plan's 429 (two keys of one owner share its
          plan window), on routes Rust answers; a third key of that owner (its own bucket fresh) then on the chat
          history, the engineer poll, the studies, the chat message and the dispute
  edges   the routes whose units read a key caller with care (tenant_scope's refusals of a key and its reads before
          counting, the job socket, the cancel, the card's press and change, the reading stop, the check confirmation,
          the review's decision and re-run, the chat message, the send-back, the face picks, the chat history and the
          engineer poll, the studies; by the owner's key, its key with no organisation and a colleague's), each asked
          with the owner's plan window set one short of its rate
          (`plan:<owner>`, before the request) and again set at its rate: a request counted twice against the plan
          (a read before counting that counted, or a hand-over to Python after the credential was resolved that did not
          give its count back) is Python's 429 on one side only, and the window's count after each request is in the
          answer line. A part whose stored check only Python reads (`scout.json` nested past the front door's reader)
          makes the reading stop hand over after the credential; a job of no part is cancelled here. The job socket is
          opened with a bearer key beside, or instead of, the header credentials (it reads no Authorization), and the
          credential headers are sent twice (the limiter counts the last, the dependency reads the first)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PG = ["docker", "exec", "-i", "hexera-record-postgres-1", "psql", "-q", "-At", "-v", "ON_ERROR_STOP=1",
      "-U", "meshpipeline", "-d", "meshpipeline"]
REDIS = ["docker", "exec", "-i", "hexera-record-redis-1", "redis-cli"]
ORG_A = "0a000000-0000-4000-8000-000000000001"
ORG_B = "0b000000-0000-4000-8000-000000000001"


def key(ident: str, n: int) -> tuple[str, str]:
    """(key_prefix, secret): made-up, base62 identifier, a token_urlsafe-shaped secret."""
    secret = hashlib.sha256(f"check-api-keys-{n}".encode()).hexdigest()[:43].replace("a", "-").replace("e", "_")
    return f"hx_live_{ident}", secret


# name -> (identifier, owner, organization, plan, last_used, revoked, expires, stored hash in capitals)
KEYS = {
    "rec": ("ChkRecUser01", "recorder-user", ORG_A, "", None, None, None, False),
    "rita": ("ChkRita00001", "recorder@example.com", ORG_A, "", "'2026-12-01 10:00:00+00'", None, None, False),
    "other": ("ChkOther0001", "other@example.com", ORG_B, "", None, None, None, False),
    "noorg": ("ChkNoOrg0001", "recorder-user", None, "", None, None, None, False),
    "gone": ("ChkGoneUser1", "nobody@example.com", None, "", None, None, None, False),
    "fresh": ("ChkFresh0001", "recorder-user", ORG_A, "", "'2099-01-01 00:00:00+00'", None, None, False),
    "future": ("ChkFuture001", "recorder-user", ORG_A, "", None, None, "'2099-06-01 00:00:00+00'", False),
    # (an owner with few requests: the team plan's 600 a minute counts every key of its owner, and the check must
    # not depend on how fast a server answers)
    "team": ("ChkTeamPlan1", "recorder@example.com", ORG_A, "team", None, None, None, False),
    "starter": ("ChkStarter01", "recorder@example.com", ORG_A, " Starter", None, None, None, False),
    "expired": ("ChkExpired01", "recorder-user", ORG_A, "", None, None, "'2026-12-01 00:00:00+00'", False),
    "revoked": ("ChkRevoked01", "recorder-user", ORG_A, "", None, "'2026-12-02 12:00:00+00'", None, False),
    "lim1": ("ChkLimitOne1", "limited@example.com", None, "", None, None, None, False),
    "lim2": ("ChkLimitTwo2", "limited@example.com", None, "", None, None, None, False),
    # (a third key of the limited owner: its own transport bucket fresh while the owner's plan window is spent)
    "lim3": ("ChkLimitThr3", "limited@example.com", None, "", None, None, None, False),
}
PRESENTED = {}
for n, (name, spec) in enumerate(KEYS.items()):
    prefix, secret = key(spec[0], n)
    PRESENTED[name] = f"{prefix}_{secret}"

VALID_OF = {  # the keys that resolve, per owner the recorded requests name
    "recorder-user": ["rec", "noorg", "fresh", "future"],
    "recorder@example.com": ["rita", "starter", "team"],
    "other@example.com": ["other"],
    "nobody@example.com": ["gone"],
}
REFUSED = [
    ("expired", lambda: "Bearer " + PRESENTED["expired"]),
    ("revoked", lambda: "Bearer " + PRESENTED["revoked"]),
    ("forged", lambda: "Bearer " + PRESENTED["rec"][:-4] + "zzzz"),
    ("malformed", lambda: "Bearer not-a-key-of-ours"),
    ("bad-identifier", lambda: "Bearer hx_live_Chk-Rec_secretsecret"),
    ("no-secret", lambda: "Bearer hx_live_ChkRecUser01"),
    ("wrong-prefix", lambda: "Bearer " + PRESENTED["rec"].replace("hx_live_", "hx_test_")),
    ("unknown-prefix", lambda: "Bearer hx_live_ChkUnknown01_" + PRESENTED["rec"].rsplit("_", 1)[-1]),
    ("latin1-secret", lambda: "Bearer " + PRESENTED["rec"] + "\xe9"),
    ("empty-bearer", lambda: "Bearer "),
]


def psql(sql: str) -> str:
    return subprocess.run(PG, input=sql.encode(), check=True, capture_output=True).stdout.decode()


#: the key callers a route's own live check sends in place of its header caller (check_chat_history.sh,
#: check_opus_message.sh, check_dispute.sh, check_study_engine.sh; their KEYED share): per header owner, its keys that
#: resolve (its organisation's, one with no organisation so owner scope alone, one expiring later), a colleague's key in
#: the same organisation, one naming a plan whose rate is the deployment's, another tenant's key, and keys refused
#: (revoked, expired, forged, a token not of ours). Weighted; no key whose plan sets its own rate (`team`), so no plan
#: 429 depends on how fast the two servers answer.
ROUTE_KEYS = {
    "recorder-user": [("rec", 6), ("noorg", 3), ("future", 2), ("rita", 3), ("starter", 1), ("other", 1),
                      ("revoked", 1), ("expired", 1), ("forged", 1), ("malformed", 1)],
    "other@example.com": [("other", 4), ("rec", 1), ("revoked", 1)],
}


def route_keys_ready() -> None:
    """The check's key rows on top of seed.sql (a route check calls this after db_reset.sh)."""
    psql("DELETE FROM api_keys WHERE id::text LIKE '0d0ec000-%';\n")
    prepare("")


def route_caller(rng, share: float, owner: str | None) -> tuple[str, dict]:
    """(label, credential headers) for one ask whose header caller is `owner` (None: no credential): the header caller
    itself, or, with probability `share`, a key caller drawn from ROUTE_KEYS. `rng` is the check's own second Random,
    so the parts it draws are the same with or without key callers."""
    pick = rng.random()
    if owner not in ROUTE_KEYS or pick >= share:
        return "header", ({"X-User-Id": owner} if owner is not None else {})
    names = [n for n, w in ROUTE_KEYS[owner] for _ in range(w)]
    name = names[rng.randrange(len(names))]
    refused = dict(REFUSED)
    if name in PRESENTED and name not in refused:
        return f"key:{name}", {"Authorization": "Bearer " + PRESENTED[name]}
    return f"key:{name}", {"Authorization": refused[name]()}


def caller_tally(tally: dict, label: str, by_rust: bool, status) -> None:
    """Per key caller drawn: how many asks, and how many Rust answered (the header caller is not tallied)."""
    if label == "header":
        return
    k = f"{label} {status} by {'Rust' if by_rust else 'Python'}"
    tally[k] = tally.get(k, 0) + 1


#: the edges profile's own rows and objects (made-up): a job of no part still running, and a part (no run) whose stored
#: check is a document only Python's json.loads reads (nested past the front door's reader)
EDGE_JOB = "0d0e0000-0000-4000-8000-000000000001"
EDGE_STOP = "0d5e0000-0000-4000-8000-000000000001"
S7 = "0a5e0000-0000-4000-8000-000000000007"
J1 = "0a10b000-0000-4000-8000-000000000001"
S1 = "0a5e0000-0000-4000-8000-000000000001"


def store():
    from minio import Minio
    return Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"),
                 access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
                 secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False,
                 region=os.environ.get("MINIO_REGION", "us-east-1")), os.environ.get("MINIO_BUCKET", "mesh-artifacts")


def clear_parts() -> None:
    """The objects the edges profile's parts hold, gone (what a run of either side wrote there)."""
    c, bucket = store()
    for sid in (EDGE_STOP, S7):
        for o in list(c.list_objects(bucket, prefix=f"sessions/{sid}/", recursive=True)):
            c.remove_object(bucket, o.object_name)


def prepare_edges() -> None:
    import io
    psql("INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, "  # noqa: S608
         "current_attempt, workspace_purged, dispatch_payload, pipeline_backend) VALUES "
         f"('{EDGE_JOB}', 'recorder-user', '{ORG_A}', 'running', '2026-12-01 10:00:00+00', '2026-12-01 10:05:00+00', "
         "'2026-12-01 10:01:00+00', 1, false, '{\"purpose\": \"structural\"}', 'celery');\n"
         "INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, domain, "
         f"created_at, updated_at) VALUES ('{EDGE_STOP}', 'recorder-user', '{ORG_A}', '[]', '[]', false, 'scratch', "
         "'2026-12-01 10:00:00+00', '2026-12-01 10:00:00+00');\n")
    clear_parts()
    c, bucket = store()
    nested = b"[" * 3000 + b"]" * 3000
    c.put_object(bucket, f"sessions/{EDGE_STOP}/geometry_check/scout.json", io.BytesIO(nested), len(nested))


def prepare(profile: str = "") -> None:
    rows = []
    for n, (name, (ident, owner, org, plan, used, revoked, expires, upper)) in enumerate(KEYS.items()):
        prefix, secret = key(ident, n)
        digest = hashlib.sha256(secret.encode()).hexdigest()
        org_sql = f"'{org}'" if org else "NULL"
        rows.append(
            f"('0d0ec000-0000-4000-8000-{n:012d}', '{owner}', {org_sql}, 'check {name}', "
            f"'{prefix}', '{digest.upper() if upper else digest}', '{plan}', '2026-11-01 09:00:00+00', "
            f"{used or 'NULL'}, {revoked or 'NULL'}, {expires or 'NULL'})")
    # every value is the check's own (no input reaches this text)
    psql("INSERT INTO api_keys (id, owner_id, organization_id, name, key_prefix, key_hash, plan, created_at, "
         "last_used_at, revoked_at, expires_at) VALUES\n" + ",\n".join(rows) + ";\n")  # noqa: S608
    if profile == "edges":
        prepare_edges()


# ------------------------------------------------------------------ requests

def ws_open(port: int, path: str, headers: dict) -> str:
    """A WebSocket opened with these headers (a list value: the header sent once per value): what it saw, as
    check_websocket.py tells it (the first three messages, the close, the handshake's refusal, or quiet)."""
    import asyncio

    import websockets
    import websockets.datastructures

    pairs = [(k, one) for k, v in headers.items() for one in (v if isinstance(v, list) else [v])]
    # each header value sent as its latin-1 bytes, as `send` sends them (websockets encodes the handshake as UTF-8,
    # the same bytes for ASCII), so a value beyond ASCII reaches the server as the byte it names
    websockets.datastructures.Headers.serialize = lambda self: str(self).encode("latin-1")

    async def go():
        seen = []
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}{path}", additional_headers=pairs,
                                          open_timeout=10) as ws:
                while len(seen) < 3:
                    msg = await asyncio.wait_for(ws.recv(), timeout=4)
                    seen.append(mask(msg if isinstance(msg, str) else repr(msg)))
        except websockets.ConnectionClosed as e:
            seen.append(f"closed {e.rcvd.code if e.rcvd else None} {e.rcvd.reason if e.rcvd else None}")
        except websockets.InvalidStatus as e:
            seen.append(f"refused {e.response.status_code}")
        except websockets.InvalidMessage:
            # no HTTP answer at all (uvicorn's websockets drops a handshake with a header byte past 0x7F)
            seen.append("dropped")
        except TimeoutError:
            seen.append("quiet")
        return " | ".join(seen)

    return asyncio.run(go())


def send(port: int, method: str, path: str, headers: dict, body: str | None):
    data = body.encode() if body is not None else b""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    conn.putrequest(method, path, skip_accept_encoding=True)
    for k, v in headers.items():
        for one in (v if isinstance(v, list) else [v]):  # a list: the header sent once per value
            conn.putheader(k, one.encode("latin-1"))
    if body is not None or method in ("POST", "PUT", "PATCH"):
        conn.putheader("Content-Length", str(len(data)))
    conn.endheaders()
    if data:
        conn.send(data)
    r = conn.getresponse()
    raw = r.read()
    conn.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, raw


KEPT_HEADERS = ("content-type", "retry-after", "content-disposition", "cache-control", "location", "vary",
                "content-encoding", "x-content-type-options", "x-frame-options", "referrer-policy",
                "strict-transport-security", "access-control-allow-origin")

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
EPOCH = re.compile(r"(?<![\d.])1[78]\d{8}(?:\.\d+)?(?![\d])")
SEEDED = set(UUID.findall(open(os.path.join(ROOT, "rust/tools/seed.sql")).read())) | {
    f"0d0ec000-0000-4000-8000-{n:012d}" for n in range(len(KEYS))} | {ORG_A, ORG_B}
SEEDED_HEADS = {u.replace("-", "")[:12] for u in SEEDED}
KNOWN_KEYS = set(PRESENTED.values()) | {key(spec[0], n)[0] for n, spec in enumerate(KEYS.values())}
MINTED = re.compile(r"hx_live_[A-Za-z0-9]{12}(?:_[A-Za-z0-9_-]+)?")
NOW = time.time()
#: the transport limiter's bucket of each presented key (hardening.caller_identity), by the key's name
KEY_BUCKETS = {f"key:{hashlib.sha256(v.encode('latin-1')).hexdigest()[:32]}": f"key:<{k}>" for k, v in PRESENTED.items()}


def mask(text: str) -> str:
    def stamp(mo):
        s = mo.group(0)
        try:
            t = dt.datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=dt.UTC)
            if abs(t.timestamp() - NOW) < 2 * 86400:
                return "<now>"
        except ValueError:
            pass
        return s
    text = STAMP.sub(stamp, text)
    text = EPOCH.sub(lambda mo: "<epoch>" if abs(float(mo.group(0)) - NOW) < 2 * 86400 else mo.group(0), text)
    text = UUID.sub(lambda mo: mo.group(0) if mo.group(0) in SEEDED else "<uuid>", text)
    text = MINTED.sub(lambda mo: mo.group(0) if mo.group(0) in KNOWN_KEYS else "<minted key>", text)
    text = re.sub(r"(X-Amz-(?:Date|Signature|Credential)=)[^&\"\s]+", r"\1<amz>", text)
    text = re.sub(r'("ticket": ?")[^"]+', r"\1<ticket>", text)
    text = re.sub(r"wsticket:[A-Za-z0-9_-]+", "wsticket:<ticket>", text)
    # the key of the turn a send-back or a message queued for Opus: a fresh uuid4 on each side
    text = re.sub(r'("engineer_reply": ?")[0-9a-f]{32}"', r'\1<turn key>"', text)
    # a build's id is its record's uuid, cut (build_ledger_record); a build made in the run has a random one
    text = re.sub(r"\bb_([0-9a-f]{12})\b", lambda mo: mo.group(0) if mo.group(1) in SEEDED_HEADS else "b_<new>", text)
    return text


def since_start(row: str) -> str:
    """A row's `"seconds": N` blanked where N is the time from its `started_at` to now (within ten minutes)."""
    try:
        started = dt.datetime.fromisoformat(json.loads(row)["started_at"]).timestamp()
    except (ValueError, KeyError, TypeError):
        return row
    return re.sub(r'"seconds": (\d+(?:\.\d+)?)',
                  lambda mo: '"seconds": <since started>' if abs(float(mo.group(1)) - (NOW - started)) < 600
                  else mo.group(0), row)


def shown(status, headers, raw) -> str:
    kept = []
    for h in KEPT_HEADERS:
        if h in headers:
            v = headers[h]
            if h == "retry-after":
                v = "<seconds>" if v.isdigit() and 0 < int(v) <= 60 else v
            kept.append(f"{h}={mask(v)}")
    ctype = headers.get("content-type", "")
    if ctype.startswith(("application/json", "text/")) and headers.get("content-encoding") != "gzip":
        body = mask(raw.decode("utf-8", "replace"))
        if len(body) > 200_000:
            body = f"<{len(body)} chars, sha256 {hashlib.sha256(body.encode()).hexdigest()[:16]}>"
    else:
        body = f"<{len(raw)} bytes, sha256 {hashlib.sha256(raw).hexdigest()[:16]}>"
    return f"{status} [{' '.join(kept)}] {body}"


def keyed(headers: dict, authorization: str) -> dict:
    out = {k: v for k, v in headers.items() if k.lower() not in ("x-user-id", "x-user-sig", "x-api-key",
                                                                 "authorization")}
    out["Authorization"] = authorization
    return out


#: routes whose answer lists rows in the order Postgres happens to give them (`by_state` from a GROUP BY with no
#: ORDER BY), Python's and Rust's alike: seen in either order between two runs of the same server, so not compared
#: here. They read no Authorization (behind X-Admin-Key).
UNORDERED = {"/api/v1/admin/repair/throughput"}


def mix_cases():
    """(label, method, path, headers, body), in order. Callables stand for a value the run learns (a minted key)."""
    inputs = [json.loads(line) for line in open(os.path.join(ROOT, "rust/app-cases/http-inputs.jsonl"))]
    cases = []
    turn = dict.fromkeys(VALID_OF, 0)
    for i, d in enumerate(inputs):
        owner = d.get("headers", {}).get("X-User-Id")
        if owner not in VALID_OF or d["path"] in UNORDERED:
            continue
        base = (d["method"], d["path"], d["headers"], d.get("body"))
        valid = VALID_OF[owner]
        first = valid[0]
        cases.append((f"{d['name']}#{first}", *base[:2], keyed(base[2], "Bearer " + PRESENTED[first]), base[3]))
        if len(valid) > 1:
            other = valid[1 + turn[owner] % (len(valid) - 1)]
            turn[owner] += 1
            cases.append((f"{d['name']}#{other}", *base[:2], keyed(base[2], "Bearer " + PRESENTED[other]), base[3]))
        if i % 4 == 0:
            label, auth = REFUSED[(i // 4) % len(REFUSED)]
            cases.append((f"{d['name']}#{label}", *base[:2], keyed(base[2], auth()), base[3]))
        if i % 9 == 0:  # the header spellings of the scheme and of the value
            spelled = ["bearer  {k}  ", "BEARER {k}", " Bearer\t{k}", "Token {k}"][(i // 9) % 4]
            cases.append((f"{d['name']}#spelled", *base[:2],
                          keyed(base[2], spelled.format(k=PRESENTED[first])), base[3]))
    return cases


def signed(headers: dict) -> dict:
    """A console request as the deployment's settings ask for it: X-API-Key when MESH_API_KEY is set, X-User-Sig when
    USER_TOKEN_SECRET is."""
    import hmac
    out = dict(headers)
    user = out.get("X-User-Id")
    if isinstance(user, list):
        return out
    if user and os.environ.get("MESH_API_KEY") and "X-API-Key" not in out:
        out["X-API-Key"] = os.environ["MESH_API_KEY"]
    if user and os.environ.get("USER_TOKEN_SECRET") and "X-User-Sig" not in out:
        out["X-User-Sig"] = hmac.new(os.environ["USER_TOKEN_SECRET"].encode("utf-8", "surrogateescape"), user.encode(),
                                     hashlib.sha256).hexdigest()
    return out


def management_cases():
    console = {"X-User-Id": "recorder-user", "Content-Type": "application/json"}
    rec = "Bearer " + PRESENTED["rec"]
    minted = lambda got: "Bearer " + got.get("minted", "hx_live_NoKeyMinted_none")  # noqa: E731
    cases = [
        ("mint", "POST", "/api/v1/api-keys", console, json.dumps({"name": "check pipeline key"})),
        ("minted-projects", "GET", "/api/v1/projects", {}, None, minted),
        ("minted-credits", "GET", "/api/v1/credits", {}, None, minted),
        ("minted-organization", "GET", "/api/v1/organization", {}, None, minted),
        ("key-lists-keys", "GET", "/api/v1/api-keys", {}, None, minted),
        ("key-mints-key", "POST", "/api/v1/api-keys", {"Content-Type": "application/json"},
         json.dumps({"name": "self renewing"}), minted),
        ("key-mints-bad-body", "POST", "/api/v1/api-keys", {"Content-Type": "application/json"},
         json.dumps({"name": 7}), minted),
        ("key-lists-bad-limit", "GET", "/api/v1/api-keys?limit=x", {}, None, minted),
        ("key-revokes-key", "DELETE", "/api/v1/api-keys/0d0ec000-0000-4000-8000-000000000000", {}, None, minted),
        ("key-revokes-bad-id", "DELETE", "/api/v1/api-keys/not-a-uuid", {}, None, minted),
        ("refused-key-lists", "GET", "/api/v1/api-keys", {}, None, lambda got: "Bearer " + PRESENTED["revoked"]),
        ("console-lists", "GET", "/api/v1/api-keys?limit=100", {"X-User-Id": "recorder-user"}, None),
        ("console-revokes-minted", "DELETE", None, {"X-User-Id": "recorder-user"}, None),
        ("revoked-minted-projects", "GET", "/api/v1/projects", {}, None, minted),
        ("revoked-minted-credits", "GET", "/api/v1/credits", {}, None, minted),
        ("erasure-by-key", "POST", "/api/v1/account/erasure", {"Content-Type": "application/json"},
         json.dumps({"confirm_email": "recorder-user"}), lambda got: rec),
        ("export-by-key", "GET", "/api/v1/account/export", {}, None, lambda got: rec),
        ("repair-settings-by-key", "PUT", "/api/v1/organization/repair-settings", {"Content-Type": "application/json"},
         json.dumps({"auto_accept_repairs": True}), lambda got: "Bearer " + PRESENTED["rita"]),
        ("standard-by-key", "PUT", "/api/v1/organization/meshing-standard", {"Content-Type": "application/json"},
         json.dumps({"text": "made-up words"}), lambda got: "Bearer " + PRESENTED["rita"]),
        ("console-lists-after", "GET", "/api/v1/api-keys?limit=100", {"X-User-Id": "recorder-user"}, None),
    ]
    # a credential header twice: the limiter reads the last, the dependency the first (Python's)
    basic = "Basic dXNlcjpwYXNz"
    cases += [
        ("twice-key-then-basic", "GET", "/api/v1/credits", {"Authorization": [rec, basic]}, None),
        ("twice-basic-then-key", "GET", "/api/v1/credits", {"Authorization": [basic, rec]}, None),
        ("twice-user", "GET", "/api/v1/credits", {"X-User-Id": ["recorder-user", "other@example.com"]}, None),
        ("twice-user-organization", "GET", "/api/v1/organization",
         {"X-User-Id": ["other@example.com", "recorder@example.com"]}, None),
        ("twice-key-standard", "GET", "/api/v1/organization/meshing-standard",
         {"Authorization": ["Bearer " + PRESENTED["rita"], rec]}, None),
        ("twice-basic-then-key-ticket", "POST", "/api/v1/ws/ticket",
         {"Authorization": [basic, rec], "X-User-Id": "recorder-user", "Content-Type": "application/json"},
         json.dumps({"job_id": "0a10b000-0000-4000-8000-000000000001"})),
        ("twice-key-repair", "PUT", "/api/v1/organization/repair-settings",
         {"Authorization": [rec, basic], "Content-Type": "application/json"}, json.dumps({"auto_accept_repairs": False})),
        # a key beside the header credentials (signed, in the gated profile): the key decides who calls
        ("key-and-user", "GET", "/api/v1/organization", {"Authorization": rec, "X-User-Id": "other@example.com"},
         None),
        ("key-and-user-projects", "GET", "/api/v1/projects", {"Authorization": rec, "X-User-Id": "other@example.com"},
         None),
        # a bearer that is not one of ours beside a (signed) user: the key path's 401, the user's bucket
        ("junk-bearer-and-user", "GET", "/api/v1/credits", {"Authorization": "Bearer junk",
                                                            "X-User-Id": "recorder-user"}, None),
        # what str.strip() strips that a space test would not
        ("nbsp-nel-around-key", "GET", "/api/v1/credits", {"Authorization": "Bearer \xa0" + PRESENTED["rec"] + "\x85"},
         None),
        ("nel-before-scheme", "GET", "/api/v1/credits", {"Authorization": "\x85Bearer " + PRESENTED["rec"]}, None),
    ]
    secret = os.environ.get("USER_TOKEN_SECRET", "")
    if secret:  # (gated) the signature twice: the limiter proves the last, the dependency checks the first
        import hmac
        right = hmac.new(secret.encode(), b"recorder-user", hashlib.sha256).hexdigest()
        wrong = "0" * 64
        for label, sigs in (("twice-sig-wrong-first", [wrong, right]), ("twice-sig-right-first", [right, wrong])):
            for path in ("/api/v1/credits", "/api/v1/organization"):
                cases.append((f"{label}{path.replace('/', '-')}", "GET", path,
                              {"X-User-Id": "recorder-user", "X-User-Sig": sigs}, None))
    # the routes that take `plan_dep`: a key naming a plan is Python's, one naming none is served
    direct = json.dumps({"filename": "bracket.step", "size_bytes": 2048})
    for name in ("rec", "team", "starter", "rita", "noorg"):
        cases.append((f"upload-direct-{name}", "POST", "/api/v1/upload/direct", {"Content-Type": "application/json"},
                      direct, lambda got, name=name: "Bearer " + PRESENTED[name]))
    cases.append(("upload-direct-bad-body", "POST", "/api/v1/upload/direct", {"Content-Type": "application/json"},
                  json.dumps({"filename": ""}), lambda got: rec))
    cases.append(("finalize-unknown", "POST", "/api/v1/upload/direct/0d0ec000-0000-4000-8000-0000000000ff/finalize",
                  {"Content-Type": "application/json"}, json.dumps({"filename": "bracket.step"}), lambda got: rec))
    return cases


def console_cases():
    """The requests of http-inputs.jsonl that carry the X-User-Id of an owner the seed knows, as the console sends them
    (`signed` adds X-API-Key and X-User-Sig as the settings ask)."""
    inputs = [json.loads(line) for line in open(os.path.join(ROOT, "rust/app-cases/http-inputs.jsonl"))]
    return [(f"console-{d['name']}", d["method"], d["path"], dict(d["headers"]), d.get("body")) for d in inputs
            if d.get("headers", {}).get("X-User-Id") in VALID_OF and d["path"] not in UNORDERED
            and not d["path"].startswith("/api/v1/admin/")]  # (behind X-Admin-Key, asked in `credential_cases`)


def credential_cases():
    """(gated, text) Credential headers beyond ASCII (pen test C-08). Python compares X-API-Key, X-User-Sig and the
    admin key as the UTF-8 of their latin-1 reading (`security.secrets_equal`), so each is a wrong credential (the 401,
    the admin key's audited 403) unless its bytes are the setting's; the transport limiter proves the signature on the
    raw bytes. On header routes, the job's ticket and the admin routes; the job socket in ASCII (see below)."""
    import hmac
    mesh, secret = os.environ.get("MESH_API_KEY", ""), os.environ.get("USER_TOKEN_SECRET", "")
    admin = os.environ.get("ADMIN_API_KEY", "").strip()
    user = "recorder-user"
    right = hmac.new(secret.encode("utf-8", "surrogateescape"), user.encode(), hashlib.sha256).hexdigest()
    spellings = [
        ("key-latin1", {"X-User-Id": user, "X-API-Key": "w\xe9"}),
        ("key-right-then-latin1", {"X-User-Id": user, "X-API-Key": mesh + "\xe9"}),
        ("key-utf8-bytes", {"X-User-Id": user, "X-API-Key": mesh.encode().decode("latin-1")}),
        ("key-all-ff", {"X-User-Id": user, "X-API-Key": "\xff" * len(mesh)}),
        ("sig-latin1", {"X-User-Id": user, "X-User-Sig": right[:-1] + "\xe9"}),
        ("sig-nbsp-after", {"X-User-Id": user, "X-User-Sig": right + "\xa0"}),
        ("sig-all-ff", {"X-User-Id": user, "X-User-Sig": "\xff" * 64}),
        # a user id beyond ASCII, signed over its latin-1 reading's UTF-8 (`signed`), and with another's signature
        ("user-latin1-signed", {"X-User-Id": "r\xe9corder-user"}),
        ("user-latin1-wrong-sig", {"X-User-Id": "r\xe9corder-user", "X-User-Sig": right}),
    ]
    js = {"Content-Type": "application/json"}
    job = "0a10b000-0000-4000-8000-000000000001"
    routes = [("GET", "/api/v1/credits", {}, None), ("GET", "/api/v1/organization", {}, None),
              ("GET", "/api/v1/projects", {}, None), ("GET", "/api/v1/simulation?limit=5", {}, None),
              ("POST", "/api/v1/ws/ticket", js, json.dumps({"job_id": job}))]
    cases = [(f"{label}{path.split('?')[0].replace('/', '-')}", method, path, {**extra, **h}, body)
             for label, h in spellings for method, path, extra, body in routes]
    # The job socket never sees a header byte past 0x7F in Python: uvicorn's websockets drops such a handshake with no
    # answer (its `Headers` refuses the surrogates), and the front door hands it over (`plain_handshake`), whose proxy
    # then answers 502 for the dropped connection: a transport difference, not a credential one, so those are not asked
    # here (nor any socket under a gate key beyond ASCII, which a socket client must send as such bytes). Asked: the
    # socket's own credential reading, in ASCII.
    if mesh.isascii():
        stream = f"/api/v1/ws/{job}/stream"
        wrong = right[:-1] + ("1" if right[-1] == "0" else "0")
        cases += [("socket-signed", "WS", stream, {"X-User-Id": user}, None),
                  ("socket-key-wrong", "WS", stream, {"X-User-Id": user, "X-API-Key": mesh[:-1]}, None),
                  ("socket-sig-wrong", "WS", stream, {"X-User-Id": user, "X-User-Sig": wrong}, None),
                  ("socket-sig-tab-before", "WS", stream, {"X-User-Id": user, "X-User-Sig": "\t" + right}, None),
                  ("socket-user-spaced", "WS", stream, {"X-User-Id": f"  {user}"}, None)]
    admins = [("admin-none", {}), ("admin-latin1", {"X-Admin-Key": "w\xe9"}), ("admin-right", {"X-Admin-Key": admin}),
              ("admin-right-then-latin1", {"X-Admin-Key": admin + "\xe9"}),
              ("admin-nbsp-nel-around", {"X-Admin-Key": "\xa0" + admin + "\x85"}),
              ("admin-utf8-bytes", {"X-Admin-Key": admin.encode().decode("latin-1")}),
              ("admin-all-ff", {"X-Admin-Key": "\xff" * len(admin)})]
    cases += [(f"{label}{path.split('?')[0].replace('/', '-')}", "GET", path, h, None) for label, h in admins
              for path in ("/api/v1/admin/billing/organizations", "/api/v1/admin/ops/activity")]
    return cases


def rawsecret_cases():
    """(rawsecret) USER_TOKEN_SECRET whose bytes are not UTF-8: Python cannot make a signature (`.encode()` of the
    surrogates it read), so a request naming a user and carrying a signature is its 500, in the limiter or in
    `verify_identity`; the front door hands those over (`auth::compare_raises`) and answers the rest."""
    user = "recorder-user"
    spellings = [("signed", {"X-User-Id": user}), ("sig-junk", {"X-User-Id": user, "X-User-Sig": "x"}),
                 ("no-sig", {"X-User-Id": user, "X-User-Sig": ""}), ("no-user", {"X-User-Sig": "x"}),
                 ("blank-user-first", {"X-User-Id": [" ", user], "X-User-Sig": "x"}),
                 ("blank-user-last", {"X-User-Id": [user, " "], "X-User-Sig": "x"})]
    cases = [(f"{label}{path.replace('/', '-')}", "GET", path, h, None) for label, h in spellings
             for path in ("/api/v1/credits", "/api/v1/organization", "/api/v1/projects")]
    job = "0a10b000-0000-4000-8000-000000000001"
    cases += [(f"socket-{label}", "WS", f"/api/v1/ws/{job}/stream", h, None) for label, h in spellings[:4]]
    return cases


def signin_cases():
    """(gated, text, limits) Sign-ins (#701), each with an empty token (refused before any certificate is read): which
    rate-limit bucket each is counted in is in the Redis comparison. A forwarded address is believed only with the
    service key, compared as the header's RAW bytes against the setting's UTF-8 (`hmac.compare_digest`)."""
    mesh = os.environ.get("MESH_API_KEY", "")
    js = {"Content-Type": "application/json"}
    empty = json.dumps({"id_token": ""})
    raw_key = mesh.encode().decode("latin-1")
    spellings = [
        ("signin-fwd", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "198.51.100.20"}),
        ("signin-fwd-again", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "198.51.100.20"}),
        ("signin-fwd-spaced", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "\t198.51.100.20 "}),
        ("signin-fwd-other", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "198.51.100.21"}),
        ("signin-fwd-v6", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "2001:db8::21"}),
        ("signin-fwd-twice", {"X-API-Key": mesh, "X-Hexera-Client-Ip": ["198.51.100.22", "198.51.100.23"]}),
        ("signin-fwd-list", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "198.51.100.24, 198.51.100.25"}),
        ("signin-fwd-long", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "198.51.100." + "9" * 54}),
        ("signin-fwd-64", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "198.51.100." + "9" * 53}),
        ("signin-fwd-blank", {"X-API-Key": mesh, "X-Hexera-Client-Ip": " "}),
        ("signin-fwd-latin1", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "h\xf4te"}),
        ("signin-fwd-wrong-key", {"X-API-Key": "wrong", "X-Hexera-Client-Ip": "198.51.100.26"}),
        ("signin-fwd-no-key", {"X-Hexera-Client-Ip": "198.51.100.27"}),
        ("signin-fwd-key-latin1", {"X-API-Key": mesh + "\xe9", "X-Hexera-Client-Ip": "198.51.100.28"}),
        ("signin-no-fwd", {"X-API-Key": mesh}),
    ]
    if raw_key != mesh:
        spellings.append(("signin-fwd-raw-utf8-key", {"X-API-Key": raw_key, "X-Hexera-Client-Ip": "198.51.100.29"}))
    cases = [(label, "POST", "/auth/session", {**js, **{k: v for k, v in h.items() if k != "X-API-Key" or v}}, empty)
             for label, h in spellings]
    cases += [("signin-fwd-bad-body", "POST", "/auth/session", {**js, "X-API-Key": mesh,
               "X-Hexera-Client-Ip": "198.51.100.20"} if mesh else js, json.dumps({"id_token": 5})),
              ("signin-fwd-get", "GET", "/auth/session", {"X-API-Key": mesh, "X-Hexera-Client-Ip": "198.51.100.30"}
               if mesh else {}, None)]
    return cases


def tail_cases():
    """After everything else: the console erases other@example.com's account, then its key is presented."""
    other = "Bearer " + PRESENTED["other"]
    return [
        ("erase-other", "POST", "/api/v1/account/erasure", {"X-User-Id": "other@example.com",
                                                             "Content-Type": "application/json"},
         json.dumps({"confirm_email": "other@example.com"})),
        ("erased-key-credits", "GET", "/api/v1/credits", {"Authorization": other}, None),
        ("erased-key-projects", "GET", "/api/v1/projects", {"Authorization": other}, None),
        ("erased-key-organization", "GET", "/api/v1/organization", {"Authorization": other}, None),
        ("erased-key-runs", "GET", "/api/v1/simulation?limit=5", {"Authorization": other}, None),
    ]


def limits_cases():
    one, two = "Bearer " + PRESENTED["lim1"], "Bearer " + PRESENTED["lim2"]
    cases = []
    # the transport limiter holds each key's own bucket to 5 a minute; the plan holds the owner (both keys) to 5
    for n in range(4):
        cases.append((f"lim1-credits-{n}", "GET", "/api/v1/credits", {"Authorization": one}, None))
    for n in range(3):
        cases.append((f"lim2-projects-{n}", "GET", "/api/v1/projects", {"Authorization": two}, None))
    for n in range(4):
        cases.append((f"lim1-more-{n}", "GET", "/api/v1/billing", {"Authorization": one}, None))
    for label, auth in REFUSED[:4]:
        cases.append((f"refused-{label}", "GET", "/api/v1/credits", {"Authorization": auth()}, None))
    # over the plan's rate, a refused parameter or body is still the plan's 429 (the dependency runs first)
    cases.append(("lim2-over-bad-limit", "GET", "/api/v1/projects?limit=x", {"Authorization": two}, None))
    cases.append(("lim2-over-bad-id", "GET", "/api/v1/projects/not-a-uuid", {"Authorization": two}, None))
    cases.append(("lim2-over-bad-body", "POST", "/api/v1/upload/direct", {"Authorization": two,
                  "Content-Type": "application/json"}, json.dumps({"filename": ""})))
    cases.append(("team-key", "GET", "/api/v1/credits", {"Authorization": "Bearer " + PRESENTED["team"]}, None))
    # a key whose own bucket is fresh, its owner's plan spent: the plan's 429 on the chat history, the engineer poll,
    # the studies, the chat message and the dispute (each read before counting reads no plan; the 429 is the count's).
    # Five fill the key's own bucket (RATE_LIMIT_PER_MINUTE=5); the sixth is the transport limiter's 429, before any
    # credential is read
    three, js = "Bearer " + PRESENTED["lim3"], {"Content-Type": "application/json"}
    gone = "0a5e0000-0000-4000-8000-0000000000ff"
    cases += [
        ("lim3-over-history", "GET", f"/api/v1/chat/history/{gone}", {"Authorization": three}, None),
        ("lim3-over-engineer", "GET", f"/api/v1/chat/engineer/{gone}/k1", {"Authorization": three}, None),
        ("lim3-over-studies", "GET", f"/api/v1/parts/{gone}/studies", {"Authorization": three}, None),
        ("lim3-over-chat", "POST", "/api/v1/chat/message", {"Authorization": three, **js},
         json.dumps({"session_id": gone, "content": "hi"})),
        ("lim3-over-dispute", "POST", "/api/v1/simulation/0d0e0000-0000-4000-8000-0000000000ff/dispute",
         {"Authorization": three, **js}, json.dumps({"comment": "finer"})),
        ("lim3-bucket-full-history-bad-id", "GET", "/api/v1/chat/history/not-an-id", {"Authorization": three}, None),
    ]
    return cases


def edges_cases():
    """(label, method, path, headers, body, owner whose plan window is set before the request or None, how far short
    of the rate: 1 one short, 0 at it). Method WS: a WebSocket opened (`ws_open`)."""
    rec, rita, team = ("Bearer " + PRESENTED[k] for k in ("rec", "rita", "team"))
    basic = "Basic dXNlcjpwYXNz"
    js = {"Content-Type": "application/json"}
    cases = []

    def both(label, method, path, headers, body, owner):
        cases.append((label, method, path, headers, body, owner, 1))
        cases.append((label + "@rate", method, path, headers, body, owner, 0))

    rr, rw = "recorder-user", "recorder@example.com"
    # tenant_scope: reads before counting peeked, the refusals of a key where the handler makes them
    both("organization", "GET", "/api/v1/organization", {"Authorization": rita}, None, rw)
    both("repair-view", "GET", "/api/v1/organization/repair-settings", {"Authorization": rita}, None, rw)
    both("repair-save", "PUT", "/api/v1/organization/repair-settings", {"Authorization": rita, **js},
         json.dumps({"auto_accept_repairs": True}), rw)
    both("repair-save-bad-body", "PUT", "/api/v1/organization/repair-settings", {"Authorization": rita, **js},
         json.dumps({"auto_accept_repairs": "maybe?"}), rw)
    both("standard-view", "GET", "/api/v1/organization/meshing-standard", {"Authorization": rita}, None, rw)
    both("standard-clear", "PUT", "/api/v1/organization/meshing-standard", {"Authorization": rita, **js},
         json.dumps({"text": ""}), rw)
    both("standard-triangles", "PUT", "/api/v1/organization/meshing-standard", {"Authorization": rita, **js},
         json.dumps({"shell_elements": "triangles"}), rw)
    both("standard-words", "PUT", "/api/v1/organization/meshing-standard", {"Authorization": rita, **js},
         json.dumps({"text": "Quads on every shell, please."}), rw)
    both("standard-bad-body", "PUT", "/api/v1/organization/meshing-standard", {"Authorization": rita, **js},
         json.dumps({"text": 5}), rw)
    both("export", "GET", "/api/v1/account/export", {"Authorization": rec}, None, rr)
    both("erasure", "POST", "/api/v1/account/erasure", {"Authorization": rec, **js},
         json.dumps({"confirm_email": "recorder-user"}), rr)
    both("ticket", "POST", "/api/v1/ws/ticket", {"Authorization": rec, **js}, json.dumps({"job_id": J1}), rr)
    both("ticket-other-tenant", "POST", "/api/v1/ws/ticket", {"Authorization": rec, **js},
         json.dumps({"job_id": "0b10b000-0000-4000-8000-000000000001"}), rr)
    both("ticket-bad-id", "POST", "/api/v1/ws/ticket", {"Authorization": rec, **js}, json.dumps({"job_id": "j1"}), rr)
    both("chat-ticket", "POST", "/api/v1/ws/chat-ticket", {"Authorization": rec, **js},
         json.dumps({"session_id": S1}), rr)
    # the cancel: read before counting (peeked), then a job of no part cancelled here, the rest as found
    both("cancel-finished", "POST", f"/api/v1/simulation/{J1}/cancel", {"Authorization": rec, **js},
         json.dumps({"reason": "made-up"}), rr)
    both("cancel-unknown", "POST", "/api/v1/simulation/0d0e0000-0000-4000-8000-0000000000ff/cancel",
         {"Authorization": rec}, None, rr)
    both("cancel-bad-body", "POST", f"/api/v1/simulation/{J1}/cancel", {"Authorization": rec, **js},
         json.dumps({"reason": 5}), rr)
    both("cancel-part-running", "POST", "/api/v1/simulation/0a10b000-0000-4000-8000-000000000004/cancel",
         {"Authorization": rec}, None, rr)
    cases.append(("cancel-no-part", "POST", f"/api/v1/simulation/{EDGE_JOB}/cancel", {"Authorization": rec, **js},
                  json.dumps({"reason": "made-up stop"}), rr, 1))
    both("cancel-again", "POST", f"/api/v1/simulation/{EDGE_JOB}/cancel", {"Authorization": rec}, None, rr)
    # the reading stop: a part whose stored check only Python reads hands over after the credential (its counts given
    # back), a part with no run stopped here, a part already meshing refused
    both("stop-handed-over", "POST", f"/api/v1/geometry/{EDGE_STOP}/check/stop", {"Authorization": rec}, None, rr)
    both("stop-here", "POST", f"/api/v1/geometry/{S7}/check/stop", {"Authorization": rec}, None, rr)
    both("stop-meshing", "POST", f"/api/v1/geometry/{S1}/check/stop", {"Authorization": rec}, None, rr)
    both("stop-bad-id", "POST", "/api/v1/geometry/not-an-id/check/stop", {"Authorization": rec}, None, rr)
    # the card's press (plan_dep: a key naming a plan is Python's) and change, the confirmation, the review
    press = json.dumps({"id": "card-made-up", "revision": 1})
    both("approve", "POST", f"/api/v1/chat/card/{S1}/approve", {"Authorization": rec, **js}, press, rr)
    both("approve-team", "POST", f"/api/v1/chat/card/{S1}/approve", {"Authorization": team, **js}, press, rw)
    both("change", "POST", f"/api/v1/chat/card/{S1}/change", {"Authorization": rec, **js}, press, rr)
    both("confirm", "POST", f"/api/v1/geometry/{S7}/check/confirm", {"Authorization": rec, **js},
         json.dumps({"input_kind": "body_surface", "flow": "external"}), rr)
    both("review-decision", "POST", f"/api/v1/simulation/{J1}/review/decision", {"Authorization": rec, **js},
         json.dumps({"action": "accept", "item_id": "0d0e0000-0000-4000-8000-0000000000aa"}), rr)
    both("review-decision-bad", "POST", f"/api/v1/simulation/{J1}/review/decision", {"Authorization": rec, **js},
         json.dumps({"action": "shrug"}), rr)
    both("review-run", "POST", f"/api/v1/simulation/{J1}/review/run", {"Authorization": rec}, None, rr)
    # the chat message, the send-back and the face picks: read before counting (peeked), then answered here or handed
    # over (the counts given back)
    both("chat-missing", "POST", "/api/v1/chat/message", {"Authorization": rec, **js},
         json.dumps({"session_id": "0a5e0000-0000-4000-8000-0000000000ff", "content": "hi"}), rr)
    both("chat-empty", "POST", "/api/v1/chat/message", {"Authorization": rec, **js}, json.dumps({"session_id": S1}), rr)
    both("chat-words", "POST", "/api/v1/chat/message", {"Authorization": rec, **js},
         json.dumps({"session_id": S7, "content": "make it finer near the holes"}), rr)
    both("chat-faces-off-the-map", "POST", "/api/v1/chat/message", {"Authorization": rec, **js},
         json.dumps({"session_id": S7, "content": "", "faces": [{"id": "Face_3", "label": "my chip"}]}), rr)
    both("dispute-unknown", "POST", "/api/v1/simulation/0d0e0000-0000-4000-8000-0000000000ff/dispute",
         {"Authorization": rec, **js}, json.dumps({"comment": "finer"}), rr)
    both("dispute-empty", "POST", f"/api/v1/simulation/{J1}/dispute", {"Authorization": rec, **js}, json.dumps({}), rr)
    both("dispute-words", "POST", f"/api/v1/simulation/{J1}/dispute", {"Authorization": rec, **js},
         json.dumps({"comment": "finer at the fillet", "flags": [{"x": 0.0, "y": 0.0, "z": 0.0}]}), rr)
    both("faces-at-stage", "POST", f"/api/v1/geometry/{S7}/check/faces/at", {"Authorization": rec, **js},
         json.dumps({"point_m": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, 1.0]}), rr)
    both("faces-at-run", "POST", f"/api/v1/simulation/{J1}/faces/at", {"Authorization": rec, **js},
         json.dumps({"point_m": [0.0, 0.0, 0.0]}), rr)
    # the chat history and the engineer poll: nothing read before counting reads the caller; a hand-over after the key
    # resolved gives back its plan count. The owner's key, its key with no organisation (owner scope), a colleague's
    # key (organisation scope), another tenant's part, no such part, an id FastAPI refuses (counted, then the 422)
    noorg = "Bearer " + PRESENTED["noorg"]
    for sid_label, sid in (("s1", S1), ("s7", S7), ("stop-part", EDGE_STOP)):
        both(f"history-{sid_label}", "GET", f"/api/v1/chat/history/{sid}", {"Authorization": rec}, None, rr)
        both(f"engineer-{sid_label}", "GET", f"/api/v1/chat/engineer/{sid}/k1", {"Authorization": rec}, None, rr)
    both("history-noorg", "GET", f"/api/v1/chat/history/{S1}", {"Authorization": noorg}, None, rr)
    both("history-colleague", "GET", f"/api/v1/chat/history/{S1}", {"Authorization": rita}, None, rw)
    both("engineer-colleague", "GET", f"/api/v1/chat/engineer/{S7}/k1", {"Authorization": rita}, None, rw)
    both("history-other-tenant", "GET", "/api/v1/chat/history/0b5e0000-0000-4000-8000-000000000001",
         {"Authorization": rec}, None, rr)
    both("history-missing", "GET", "/api/v1/chat/history/0a5e0000-0000-4000-8000-0000000000ff", {"Authorization": rec},
         None, rr)
    both("history-bad-id", "GET", "/api/v1/chat/history/not-an-id", {"Authorization": rec}, None, rr)
    both("engineer-bad-id", "GET", "/api/v1/chat/engineer/not-an-id/k1", {"Authorization": rec}, None, rr)
    both("engineer-missing", "GET", "/api/v1/chat/engineer/0a5e0000-0000-4000-8000-0000000000ff/k1",
         {"Authorization": rec}, None, rr)
    # the studies: the list, a study of none, and a stop of none (read before counting from the study's rows alone)
    both("studies", "GET", f"/api/v1/parts/{S1}/studies", {"Authorization": rec}, None, rr)
    both("studies-colleague", "GET", f"/api/v1/parts/{S1}/studies", {"Authorization": rita}, None, rw)
    both("study-none", "GET", f"/api/v1/parts/{S1}/studies/st_none", {"Authorization": rec}, None, rr)
    both("study-stop-none", "POST", f"/api/v1/parts/{S1}/studies/st_none/stop", {"Authorization": rec}, None, rr)
    both("studies-other-tenant", "GET", "/api/v1/parts/0b5e0000-0000-4000-8000-000000000001/studies",
         {"Authorization": rec}, None, rr)
    # the chat message and the dispute by a colleague's key and by the owner's key with no organisation
    both("chat-words-colleague", "POST", "/api/v1/chat/message", {"Authorization": rita, **js},
         json.dumps({"session_id": S7, "content": "make it finer near the holes"}), rw)
    both("chat-words-noorg", "POST", "/api/v1/chat/message", {"Authorization": noorg, **js},
         json.dumps({"session_id": S7, "content": "make it finer near the holes"}), rr)
    both("dispute-words-noorg", "POST", f"/api/v1/simulation/{J1}/dispute", {"Authorization": noorg, **js},
         json.dumps({"comment": "finer at the fillet"}), rr)
    both("dispute-words-colleague", "POST", f"/api/v1/simulation/{J1}/dispute", {"Authorization": rita, **js},
         json.dumps({"comment": "finer at the fillet"}), rw)
    # the credential headers twice: counted in the last's buckets, resolved from the first
    both("twice-key-basic-stop", "POST", f"/api/v1/geometry/{S7}/check/stop", {"Authorization": [rec, basic]}, None,
         rr)
    both("twice-basic-key-organization", "GET", "/api/v1/organization", {"Authorization": [basic, rita],
                                                                          "X-User-Id": "recorder-user"}, None, rw)
    # the job socket: no Authorization read; the header credentials (the first of each) name the owner
    stream = f"/api/v1/ws/{J1}/stream"
    cases += [
        ("socket-key-only", "WS", stream, {"Authorization": rec}, None, None, 1),
        ("socket-key-and-user", "WS", stream, {"Authorization": rec, "X-User-Id": "recorder-user"}, None, None, 1),
        ("socket-junk-and-user", "WS", stream, {"Authorization": "Bearer junk", "X-User-Id": "recorder-user"}, None,
         None, 1),
        ("socket-other-key-and-user", "WS", stream, {"Authorization": "Bearer " + PRESENTED["other"],
                                                    "X-User-Id": "recorder-user"}, None, None, 1),
        ("socket-user-twice", "WS", stream, {"X-User-Id": ["recorder-user", "other@example.com"]}, None, None, 1),
        ("socket-user-twice-other-first", "WS", stream, {"X-User-Id": ["other@example.com", "recorder-user"]}, None,
         None, 1),
        ("socket-key-other-job", "WS", "/api/v1/ws/0b10b000-0000-4000-8000-000000000001/stream",
         {"Authorization": rec, "X-User-Id": "recorder-user"}, None, None, 1),
    ]
    return cases


def plan_window_key(owner: str, window: int) -> str:
    return f"{os.environ.get('REDIS_KEY_PREFIX', '')}rl:plan:{owner}:{window}"


def redis_cmd(*args) -> str:
    return subprocess.run(REDIS + list(args), check=True, capture_output=True).stdout.decode().strip()


def run(profile: str, port: int, log: str, out: str) -> None:
    if profile == "edges":
        cases = edges_cases()
    elif profile == "limits":
        # one minute's window for the whole sequence, in both runs
        while time.time() % 60 > 30:
            time.sleep(1)
        cases = limits_cases() + signin_cases()
    elif profile == "gated":
        # MESH_API_KEY and USER_TOKEN_SECRET set: a key needs neither; a header caller without them is refused
        mix = mix_cases()
        cases = management_cases() + mix[:240]
        cases += [(f"unsigned-{c[0]}", c[1], c[2], {"X-User-Id": "recorder-user"}, c[4]) for c in mix_cases()[:30]]
        cases += credential_cases()
        # and, last, every later one on the chat history, the engineer poll, the chat message, the dispute and the
        # studies (last: a study read's reap writes the part's builds, and the account export lists them in the table's
        # own order, which follows the order of the writes; check_study_engine.sh compares the reap's rows)
        cases += [c for c in mix[240:] if re.search(r"/chat/(history|engineer|message)|/dispute$|/studies", c[2])]
        cases += signin_cases()
    elif profile == "text":
        cases = console_cases()[:120] + credential_cases() + signin_cases()
    elif profile == "rawsecret":
        cases = rawsecret_cases()
    else:
        cases = management_cases() + mix_cases() + tail_cases()
    got: dict = {}
    answers = []
    rate = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "240"))
    preset = set()
    for case in cases:
        label, method, path, headers, body = case[:5]
        headers = signed(headers)
        owner = None
        if profile == "edges":
            owner, short = case[5], case[6]
        elif len(case) > 5:
            headers["Authorization"] = case[5](got)
        if label == "console-revokes-minted":
            path = f"/api/v1/api-keys/{got.get('minted_id', 'none')}"
        if owner:
            # the owner's plan window (and the next, should the minute turn) set `short` of the rate, well inside one
            # minute (the plan's rate is RATE_LIMIT_PER_MINUTE for a key naming no plan)
            while time.time() % 60 > 50:
                time.sleep(1)
            window = int(time.time() // 60)
            for w in (window, window + 1):
                redis_cmd("SET", plan_window_key(owner, w), str(rate - short), "EX", "90")
                preset.add(plan_window_key(owner, w))
        if method == "WS":
            answers.append(f"{label} WS {mask(path)} -> {ws_open(port, path, headers)}")
            continue
        status, rh, raw = send(port, method, path, headers, body)
        if label == "mint" and status == 201:
            minted = json.loads(raw)
            got["minted"], got["minted_id"] = minted["presented"], minted["id"]
        line = f"{label} {method} {mask(path)} -> {shown(status, rh, raw)}"
        if owner:
            # what the request counted against the plan: the window's count after it, less the rate
            counts = [redis_cmd("GET", plan_window_key(owner, w)) for w in (window, window + 1)]
            line += " plan=" + ",".join(str(int(n) - rate) if n.lstrip("-").isdigit() else "none" for n in counts)
        answers.append(line)
    time.sleep(1)
    # the plan windows the edges profile set: what each request counted in them is in its answer line; how many of
    # them are still held when the keys are read (90 s each) is the clock's, so they are not read again below
    for k in sorted(preset):
        redis_cmd("DEL", k)
    with open(out + ".answers", "w") as f:
        f.write("\n".join(answers) + "\n")
    with open(out + ".requests", "w") as f:
        f.write("\n".join(f"{c[0]}\t{'GET' if c[1] == 'WS' else c[1]} {c[2] if c[0] != 'console-revokes-minted' else ''}"
                          for c in cases) + "\n")
    tables = psql("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version' "
                  "ORDER BY 1;").split()
    rows = []
    for t in tables:
        if not re.fullmatch(r"[a-z_0-9]+", t):
            continue
        # a table name from pg_tables, checked above; no input reaches this text
        for line in psql(f'SELECT row_to_json(t)::text FROM "{t}" t;').splitlines():  # noqa: S608
            if t == "part_builds":
                # a build the cancel stopped holds its seconds since it started (`facts.seconds`): the run's clock
                line = since_start(line)
            line = mask(line)
            if t == "api_keys" and '"key_prefix":"<minted key>"' in line:  # a minted key's hash is random
                line = re.sub(r'"key_hash":"[0-9a-f]{64}"', '"key_hash":"<hash>"', line)
            rows.append(f"{t} {line}")
    with open(out + ".rows", "w") as f:
        f.write("\n".join(sorted(rows)) + "\n")
    audit = []
    for line in open(log, encoding="utf-8", errors="replace"):
        line = line.strip()
        if '"kind": "audit"' in line:
            audit.append(mask(re.sub(r'"timestamp": "[^"]*"', '"timestamp": "[ts]"', line)))
    with open(out + ".audit", "w") as f:
        f.write("\n".join(sorted(audit)) + "\n")
    names = subprocess.run(REDIS + ["--scan"], check=True, capture_output=True).stdout.decode().split()
    counts: dict = {}
    others = []
    for name in names:
        m = re.fullmatch(r"(.*)rl:(.+):(\d+)", name)
        if m:
            n = int(subprocess.run(REDIS + ["GET", name], check=True, capture_output=True).stdout or 0)
            ident = m.group(1) + KEY_BUCKETS.get(m.group(2), m.group(2))
            if m.group(2).startswith("key:") and m.group(2) not in KEY_BUCKETS:
                ident = "key:<a key not seeded: minted, or refused>"
            counts[ident] = counts.get(ident, 0) + n
            continue
        kind = subprocess.run(REDIS + ["TYPE", name], check=True, capture_output=True).stdout.decode().strip()
        size = {"list": "LLEN", "hash": "HLEN", "set": "SCARD", "zset": "ZCARD", "string": "STRLEN"}.get(kind)
        n = subprocess.run(REDIS + [size, name], check=True, capture_output=True).stdout.decode().strip() if size else ""
        if re.search(r"ticket", name):
            n = "<n>"
        others.append(f"{mask(name)} {kind} {n}")
    with open(out + ".redis", "w") as f:
        f.write("".join(f"rl:{k} {v}\n" for k, v in sorted(counts.items())))
        f.write("\n".join(sorted(others)) + "\n")


def table_writes() -> dict:
    got = {}
    for line in psql("SELECT relname, n_tup_ins, n_tup_upd, n_tup_del FROM pg_stat_user_tables ORDER BY 1;").splitlines():
        name, *n = line.split("|")
        got[name] = [int(x) for x in n]
    return got


def writes(out: str, phase: str) -> None:
    """The rows each table had inserted, updated and deleted while the server ran (pg_stat_user_tables, read before
    the server starts and after it has stopped, when every backend has flushed its counts)."""
    if phase == "before":
        json.dump(table_writes(), open(out + ".writes0", "w"))
        return
    time.sleep(2)
    before = json.load(open(out + ".writes0"))
    lines = []
    for name, now in sorted(table_writes().items()):
        delta = [a - b for a, b in zip(now, before.get(name, [0, 0, 0]), strict=True)]
        if any(delta):
            lines.append(f"{name} inserted {delta[0]} updated {delta[1]} deleted {delta[2]}")
    with open(out + ".writes", "w") as f:
        f.write("\n".join(lines) + "\n")


def answered(out: str, fallbacks: str) -> None:
    """How many key-caller requests the front door answered itself: the requests in order, each matched with the
    next fallback line naming it."""
    lines = [line.rstrip("\n") for line in open(fallbacks)] if os.path.exists(fallbacks) else []
    reqs = [line.rstrip("\n").split("\t") for line in open(out + ".requests")]
    j = 0
    rust = python = 0
    left = {}
    for _label, target in reqs:
        method, _, path = target.partition(" ")
        if j < len(lines) and lines[j].split(" ", 1) == [method, path] or (
                not path and j < len(lines) and lines[j].startswith(method + " /api/v1/api-keys/")):
            j += 1
            python += 1
            route = re.sub(r"[0-9a-f-]{36}", "{id}", path.split("?")[0])
            left[f"{method} {route}"] = left.get(f"{method} {route}", 0) + 1
        else:
            rust += 1
    print(f"     answered by Rust: {rust} of {rust + python} requests ({python} left to Python; "
          f"{len(lines) - j} fallback lines unmatched)")
    with open(out + ".left", "w") as f:
        f.write("".join(f"{n:5d} {r}\n" for r, n in sorted(left.items(), key=lambda kv: -kv[1])))


def main(argv):
    cmd = argv[1]
    if cmd == "prepare":
        prepare(argv[2] if len(argv) > 2 else "")
    elif cmd == "clear":
        clear_parts()
    elif cmd == "run":
        run(argv[2], int(argv[3]), argv[4], argv[5])
    elif cmd == "writes":
        writes(argv[2], argv[3])
    elif cmd == "answered":
        answered(argv[2], argv[3])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
