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
  gated   MESH_API_KEY and USER_TOKEN_SECRET set: the management cases and the first 240 of mix (a key needs neither
          header), and 30 header callers without the signature (refused)
  limits  RATE_LIMIT_PER_MINUTE=5: the transport limiter's 429 and the plan's 429 (two keys of one owner share its
          plan window), on routes Rust answers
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


def prepare() -> None:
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


# ------------------------------------------------------------------ requests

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
    # a build's id is its record's uuid, cut (build_ledger_record); a build made in the run has a random one
    text = re.sub(r"\bb_([0-9a-f]{12})\b", lambda mo: mo.group(0) if mo.group(1) in SEEDED_HEADS else "b_<new>", text)
    return text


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
    if user and os.environ.get("MESH_API_KEY"):
        out["X-API-Key"] = os.environ["MESH_API_KEY"]
    if user and os.environ.get("USER_TOKEN_SECRET"):
        out["X-User-Sig"] = hmac.new(os.environ["USER_TOKEN_SECRET"].encode(), user.encode(), hashlib.sha256).hexdigest()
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
    return cases


def run(profile: str, port: int, log: str, out: str) -> None:
    if profile == "limits":
        # one minute's window for the whole sequence, in both runs
        while time.time() % 60 > 30:
            time.sleep(1)
        cases = limits_cases()
    elif profile == "gated":
        # MESH_API_KEY and USER_TOKEN_SECRET set: a key needs neither; a header caller without them is refused
        cases = management_cases() + mix_cases()[:240]
        cases += [(f"unsigned-{c[0]}", c[1], c[2], {"X-User-Id": "recorder-user"}, c[4]) for c in mix_cases()[:30]]
    else:
        cases = management_cases() + mix_cases() + tail_cases()
    got: dict = {}
    answers = []
    for case in cases:
        label, method, path, headers, body = case[:5]
        headers = signed(headers)
        if len(case) > 5:
            headers["Authorization"] = case[5](got)
        if label == "console-revokes-minted":
            path = f"/api/v1/api-keys/{got.get('minted_id', 'none')}"
        status, rh, raw = send(port, method, path, headers, body)
        if label == "mint" and status == 201:
            minted = json.loads(raw)
            got["minted"], got["minted_id"] = minted["presented"], minted["id"]
        answers.append(f"{label} {method} {mask(path)} -> {shown(status, rh, raw)}")
    time.sleep(1)
    with open(out + ".answers", "w") as f:
        f.write("\n".join(answers) + "\n")
    with open(out + ".requests", "w") as f:
        f.write("\n".join(f"{c[0]}\t{c[1]} {c[2] if c[0] != 'console-revokes-minted' else ''}" for c in cases) + "\n")
    tables = psql("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version' "
                  "ORDER BY 1;").split()
    rows = []
    for t in tables:
        if not re.fullmatch(r"[a-z_0-9]+", t):
            continue
        # a table name from pg_tables, checked above; no input reaches this text
        for line in psql(f'SELECT row_to_json(t)::text FROM "{t}" t;').splitlines():  # noqa: S608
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
        prepare()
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
