"""FastAPI and pydantic judge the inputs of the routes the front door validates itself.

Writes `[case, ...]` to the file named by argv[1]. Each case is one request (route, method, raw path,
raw query, content type, body) and what the real routers answered for it: the 422 body text, or the
values the endpoint would have been called with. The routers are the app's own (`api/v1/router.py`, `api/auth.py`);
only the credential dependencies are overridden (they never add a validation error: their
parameters are optional headers) and the endpoint call is replaced, so nothing reaches a database.
`validation.rs`'s ignored test replays every case through the Rust validator
(rust/tools/check_validation.sh).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import random
import sys
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import uuid
from urllib.parse import quote, unquote

sys.path.insert(0, "src")

import fastapi.routing  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.responses import Response  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from starlette.datastructures import UploadFile as StarletteUploadFile  # noqa: E402

from meshpipeline.api.auth import router as auth_router  # noqa: E402
from meshpipeline.api.v1.router import router  # noqa: E402

# the routes whose 422s the Rust validator answers, as rust/app/src/validation.rs names them
ROUTES = {
    "GET /api/v1/projects": "/api/v1/projects",
    "PATCH /api/v1/projects/{session_id}": "/api/v1/projects/{u}",
    "GET /api/v1/simulation": "/api/v1/simulation",
    "GET /api/v1/simulation/{job_id}/signoff.html": "/api/v1/simulation/{u}/signoff.html",
    "GET /api/v1/credits/history": "/api/v1/credits/history",
    "GET /api/v1/api-keys": "/api/v1/api-keys",
    "POST /api/v1/api-keys": "/api/v1/api-keys",
    "POST /api/v1/upload/direct": "/api/v1/upload/direct",
    "POST /api/v1/upload/direct/{upload_id}/finalize": "/api/v1/upload/direct/{u}/finalize",
    "PUT /api/v1/organization/repair-settings": "/api/v1/organization/repair-settings",
    "POST /api/v1/ws/ticket": "/api/v1/ws/ticket",
    "POST /api/v1/ws/chat-ticket": "/api/v1/ws/chat-ticket",
    "POST /api/v1/account/erasure": "/api/v1/account/erasure",
    "GET /api/v1/parts/{sid}/builds/{n}": "/api/v1/parts/{u}/builds/{i}",
    "GET /api/v1/parts/{sid}/builds/{n}/outputs": "/api/v1/parts/{u}/builds/{i}/outputs",
    "GET /api/v1/parts/{sid}/builds/{n}/histogram": "/api/v1/parts/{u}/builds/{i}/histogram",
    "GET /api/v1/parts/{sid}/builds/{n}/spreads": "/api/v1/parts/{u}/builds/{i}/spreads",
    "GET /api/v1/parts/{sid}/builds/{n}/details": "/api/v1/parts/{u}/builds/{i}/details",
    "GET /api/v1/parts/{sid}/builds/{n}/quality": "/api/v1/parts/{u}/builds/{i}/quality",
    "GET /api/v1/parts/{sid}/builds/{n}/graph": "/api/v1/parts/{u}/builds/{i}/graph",
    "GET /api/v1/parts/{sid}/builds/{n}/stage-views/{build_id}/{name}":
        "/api/v1/parts/{u}/builds/{i}/stage-views/b1/surface",
    "GET /api/v1/parts/{sid}/builds/{n}/surface": "/api/v1/parts/{u}/builds/{i}/surface",
    "GET /api/v1/parts/{sid}/builds/{n}/grid-surface": "/api/v1/parts/{u}/builds/{i}/grid-surface",
    "GET /api/v1/parts/{sid}/builds/{n}/compare/{name}.png": "/api/v1/parts/{u}/builds/{i}/compare/side.png",
    "GET /api/v1/parts/{sid}/studies/{study_id}/builds/{build}/pictures/{name}":
        "/api/v1/parts/{u}/studies/st-1/builds/{i}/pictures/p.png",
    "GET /api/v1/admin/repair/queue": "/api/v1/admin/repair/queue",
    "POST /api/v1/admin/repair/jobs/{job_id}/assign": "/api/v1/admin/repair/jobs/{j}/assign",
    "POST /api/v1/admin/repair/jobs/{job_id}/decide": "/api/v1/admin/repair/jobs/{j}/decide",
    "GET /api/v1/admin/ops/activity": "/api/v1/admin/ops/activity",
    "GET /api/v1/admin/ops/organizations": "/api/v1/admin/ops/organizations",
    "GET /api/v1/admin/ops/jobs/{job_id}/run-log": "/api/v1/admin/ops/jobs/{j}/run-log",
    "POST /api/v1/admin/ops/organizations/{organization_id}/credit-grants":
        "/api/v1/admin/ops/organizations/{j}/credit-grants",
    "POST /api/v1/admin/ops/organizations/{organization_id}/manual-plan":
        "/api/v1/admin/ops/organizations/{j}/manual-plan",
    "GET /api/v1/admin/billing/organizations": "/api/v1/admin/billing/organizations",
    "GET /api/v1/admin/billing/usage": "/api/v1/admin/billing/usage",
    "GET /api/v1/admin/billing/organizations/{organization_id}/ledger":
        "/api/v1/admin/billing/organizations/{j}/ledger",
    "GET /api/v1/admin/billing/organizations/{organization_id}/invoices":
        "/api/v1/admin/billing/organizations/{j}/invoices",
    "POST /api/v1/admin/billing/organizations/{organization_id}/invoices":
        "/api/v1/admin/billing/organizations/{j}/invoices",
    "POST /api/v1/admin/billing/meter/sweep": "/api/v1/admin/billing/meter/sweep",
    "POST /api/v1/billing/checkout": "/api/v1/billing/checkout",
    "POST /api/v1/billing/credits/checkout": "/api/v1/billing/credits/checkout",
    "POST /api/v1/billing/plan": "/api/v1/billing/plan",
    "POST /auth/session": "/auth/session",
    "POST /api/v1/simulation/{job_id}/cancel": "/api/v1/simulation/{u}/cancel",
    "POST /api/v1/simulation/{job_id}/review/decision": "/api/v1/simulation/{u}/review/decision",
    "POST /api/v1/simulation/{job_id}/review/run": "/api/v1/simulation/{u}/review/run",
    "POST /api/v1/geometry/{session_id}/check/retry": "/api/v1/geometry/{u}/check/retry",
    "POST /api/v1/geometry/{session_id}/check/confirm": "/api/v1/geometry/{u}/check/confirm",
    # a multipart form: its cases go to their own file (`multipart_cases`), judged by upload_step_file.rs's test
    "POST /api/v1/upload/step-file": "/api/v1/upload/step-file",
}

OVERRIDDEN = {"principal_dep", "owner_dep", "org_dep", "plan_dep", "admin_dep"}

app = FastAPI()
app.include_router(router)
app.include_router(auth_router)
own_params: dict[str, list[str]] = {}


def _walk(dependant):
    for sub in dependant.dependencies:
        yield sub
        yield from _walk(sub)


async def _credential():
    return "recorder-user"


async def _part_session(sid: uuid.UUID):
    return str(sid)


for rc in fastapi.routing.iter_route_contexts(app.routes):
    if not isinstance(rc.original_route, fastapi.routing.APIRoute):
        continue
    for method in rc.methods or ():
        key = f"{method} {rc.path}"
        if key not in ROUTES:
            continue
        d = rc.dependant
        own_params[key] = [p.name for p in d.path_params + d.query_params + d.body_params]
        for sub in _walk(d):
            name = getattr(sub.call, "__name__", "")
            if name in OVERRIDDEN:
                app.dependency_overrides[sub.call] = _credential
            elif name == "part_session":
                app.dependency_overrides[sub.call] = _part_session
missing = set(ROUTES) - set(own_params)
assert not missing, missing


def tag(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return {"bool": v}
    if isinstance(v, int):
        return {"int": str(v)}
    if isinstance(v, float):
        return {"float": repr(v)}
    if isinstance(v, str):
        try:
            v.encode("utf-8")
        except UnicodeEncodeError:  # a lone surrogate: no UTF-8 spelling, the Rust side leaves it to Python
            return {"lone_surrogate": True}
        return {"str": v}
    if isinstance(v, uuid.UUID):
        return {"uuid": str(v)}
    if isinstance(v, BaseModel):
        return {"model": {k: tag(getattr(v, k)) for k in type(v).model_fields}}
    if isinstance(v, StarletteUploadFile):
        v.file.seek(0)
        return {"file": {"filename": v.filename, "sha256": hashlib.sha256(v.file.read()).hexdigest()}}
    if isinstance(v, list):
        return {"list": [tag(x) for x in v]}
    if isinstance(v, dict):
        return {"dict": {k: tag(x) for k, x in v.items()}}
    raise TypeError(type(v))


async def _stub(*, dependant, values, is_coroutine):
    names = own_params[_current[0]]
    got = {"values": {k: tag(values[k]) for k in names if k in values}}
    # ASCII escapes: a value may hold a lone surrogate (the case only needs to say it was accepted)
    return Response(json.dumps(got), media_type="application/json")


fastapi.routing.run_endpoint_function = _stub
_current = [""]


async def call(method, raw_path, raw_query, content_type, body: bytes):
    headers = [(b"host", b"testserver")]
    if content_type is not None:
        headers.append((b"content-type", content_type.encode("latin-1")))
    if body:
        headers.append((b"content-length", str(len(body)).encode()))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "server": ("testserver", 80), "client": ("127.0.0.1", 1), "root_path": "",
        "path": unquote(raw_path), "raw_path": raw_path.encode("ascii"),
        "query_string": raw_query.encode("ascii"), "headers": headers,
    }
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    out = {"status": None, "body": b""}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"] = message["status"]
        elif message["type"] == "http.response.body":
            out["body"] += message.get("body", b"")

    try:
        await app(scope, receive, send)
    except Exception as e:  # what Starlette's outermost layer turns into the blameless 500
        return 500, f"unhandled {type(e).__name__}"
    return out["status"], out["body"].decode("utf-8")


rnd = random.Random(20261220)
U = "0a5e0000-0000-4000-8000-000000000001"

# --- inputs ---------------------------------------------------------------------------------------

INT_TEXT = [
    "", "0", "5", "-3", "+7", " 5", "5 ", "5.0", "5.00", "5.", ".5", "5.5", "-0", "00", "007", "1_000",
    "1__0", "_1", "1_", "1e3", "abc", "0x10", "9223372036854775807", "9223372036854775808",
    "-9223372036854775808", "-9223372036854775809", "99999999999999999999999", "1,000", "+", "-",
    "- 5", "+-5", "5_0.0", "5.0_0", "-0.0", "0.000", "1.10", "١", "５", "5\u00a0", "\u20035",
    "\u30005", "\t5", "5\n", "\x0b5", "\x1c5", "5\x00", "\u20285", "\u180e5", "\ufeff5", "\u200b5",
    "1" * 18, "1" * 19, "9" * 19, "1" * 40, "0" * 30 + "7", "TRUE", "true", "none", "null", "NaN",
    "inf", "1 0", "٣.0", "5.0 ", " 5.0", "+0", "-00_1", "1_2_3", "12345678901234567890.000",
]
BOOL_TEXT = ["", "true", "false", "True", "FALSE", "1", "0", "yes", "no", "YES", "On", "off", "t",
             "F", "y", "N", "2", "01", "true ", " true", "tru", "1.0", "-1", "\u212a", "ON", "oN"]
TEXT = ["", "a", "ab", "abc", "x" * 31, "x" * 32, "x" * 33, "é" * 32, "é" * 33, "😀" * 32,
        "😀" * 33, "\u00e9\U0001f600", "\x00", "\n\t", '"', "\\", "\x7f", "\u2028", "ü", "日本"]


def rand_text(alphabet, lo, hi):
    return "".join(rnd.choice(alphabet) for _ in range(rnd.randint(lo, hi)))


def encode_query_value(s):
    # most values percent-encoded as a browser would, some spelt with `+` for a space, some raw
    r = rnd.random()
    if r < 0.6:
        return quote(s, safe="")
    if r < 0.8:
        return quote(s, safe="").replace("%20", "+")
    return "".join(c if 0x21 <= ord(c) < 0x7f and c not in "&#%+" else quote(c, safe="") for c in s)


RAW_QUERY_BITS = ["%", "%2", "%zz", "%FF", "%C3", "%C3%28", "%E2%82", "%F0%9F%98", "%ED%A0%80",
                  "%C0%AF", "+", "%2B", "%20", "%00", "%25", "=", "%3D", "%26"]


def int_values():
    vals = list(INT_TEXT)
    for _ in range(60):
        vals.append(rand_text("0123456789+-._ e", 0, 7))
    return vals


def query_cases(names_ints, names_bools=(), names_text=()):
    """Raw query strings over the route's parameters: each value alone, pairs, repeats, odd keys."""
    out = [""]
    for name in names_ints:
        for v in int_values():
            out.append(f"{name}={encode_query_value(v)}")
        for bits in RAW_QUERY_BITS:
            out.append(f"{name}=5{bits}")
            out.append(f"{name}={bits}5")
        out += [name, f"{name}=", f"{name}=1&{name}=x", f"{name}=x&{name}=2", f"{quote(name)}=3",
                "".join(f"%{ord(c):02X}" for c in name) + "=4", f"{name.upper()}=x", f"{name}%20=x",
                f"{name}=3&&", f"&{name}=x&", f"{name}=1=2", f"x=1&{name}=-", f"{name}+=x", f"+{name}=x"]
    for name in names_bools:
        for v in BOOL_TEXT:
            out.append(f"{name}={encode_query_value(v)}")
        out += [name, f"{name}=", f"{name}=true&{name}=maybe"]
    for name in names_text:
        for v in TEXT:
            out.append(f"{name}={encode_query_value(v)}")
        for bits in RAW_QUERY_BITS:
            out.append(f"{name}=a{bits}b")
        out += [name, f"{name}=", f"{name}=a&{name}=b"]
    allnames = list(names_ints) + list(names_bools) + list(names_text)
    for _ in range(80):
        parts = []
        for _ in range(rnd.randint(1, 4)):
            n = rnd.choice(allnames + ["x", "cursor", "limit"])
            v = rnd.choice(int_values() + BOOL_TEXT + TEXT)
            parts.append(f"{n}={encode_query_value(v)}")
        out.append("&".join(parts))
    return out


# body fields per route: name -> kind
MODELS = {
    "PATCH /api/v1/projects/{session_id}": {"name": "text"},
    "POST /api/v1/api-keys": {"name": "text"},
    "POST /api/v1/upload/direct": {"filename": "text", "size_bytes": "int"},
    "POST /api/v1/upload/direct/{upload_id}/finalize": {"filename": "text"},
    "PUT /api/v1/organization/repair-settings": {"auto_accept_repairs": "bool"},
    "POST /api/v1/ws/ticket": {"job_id": "text"},
    "POST /api/v1/ws/chat-ticket": {"session_id": "text"},
    "POST /api/v1/account/erasure": {"confirm_email": "text"},
    "POST /api/v1/admin/repair/jobs/{job_id}/assign": {"operator": "text", "claim": "bool", "holder": "text"},
    "POST /api/v1/admin/repair/jobs/{job_id}/decide": {"decision": "text", "actor": "text", "reason": "text",
                                                       "notes": "text", "strategy": "text"},
    "POST /api/v1/admin/ops/organizations/{organization_id}/credit-grants": {"amount": "int", "operation_id": "uuid",
                                                                             "reason": "text"},
    "POST /api/v1/admin/ops/organizations/{organization_id}/manual-plan": {"plan": "text"},
    "POST /api/v1/admin/billing/organizations/{organization_id}/invoices": {
        "amount": "int", "currency": "text", "description": "text", "days_until_due": "int", "operation_id": "uuid"},
    "POST /api/v1/billing/checkout": {"plan": "text"},
    "POST /api/v1/billing/credits/checkout": {"quantity": "int"},
    "POST /api/v1/billing/plan": {"plan": "text"},
    "POST /auth/session": {"id_token": "text", "organization_name": "text"},
    # `CancelIn | None = None`, `RetryIn | None = None`: no body and null are None
    "POST /api/v1/simulation/{job_id}/cancel": {"reason": "text"},
    "POST /api/v1/simulation/{job_id}/review/decision": {
        "item_id": "uuid", "group_key": "text", "action": "literal:accept,leave,redirect,apply_all", "text": "text"},
    "POST /api/v1/geometry/{session_id}/check/retry": {"step": "literal:scout,naming"},
}

LONG = {"text": ["x" * n for n in (0, 1, 2, 3, 4, 31, 32, 33, 63, 64, 65, 127, 128, 129, 255, 256, 257, 499, 500, 501,
                                   1023, 1024, 1025, 1999, 2000, 2001, 3999, 4000, 4001)]
                + ["é" * n for n in (3, 4, 32, 33, 128, 129, 256, 257)]
                + ["😀" * n for n in (3, 4, 32, 33, 64, 65, 128, 129)]}
JSON_INTS = ["0", "1", "-1", "5", "100", "101", "365", "366", "10000000", "10000001", "-0", "1.0", "1.5",
             "0.0", "-0.0", "1e2", "1E2", "1e-2", "2.5e1", "1e18", "9.2e18", "9.3e18", "1e19", "1e300",
             "9223372036854775807", "9223372036854775808", "-9223372036854775809", "18446744073709551616",
             "123456789012345678901234567890", "true", "false", "null", '"5"', '" 5 "', '"5.0"', '"5.5"',
             '"abc"', '""', '"1_0"', '"-0"', '"1e2"', "[]", "{}", "[1]", '{"a":1}', '"\u00a07"', "1.0000001",
             "4.5e15", "0.1", "-5", "-1e2", "99.0", "100.0", "100.5"]
JSON_BOOLS = ["true", "false", "0", "1", "2", "-1", "0.0", "1.0", "-0.0", "1.5", "2.0", "1e30", "null",
              '"yes"', '"no"', '"TRUE"', '"off"', '"On"', '"2"', '""', '" true"', "[]", "{}", '"t"',
              "123456789012345678901234567890"]
JSON_UUIDS = [f'"{U}"', f'"{U.upper()}"', f'"{U.replace("-", "")}"', f'"{{{U}}}"', f'"urn:uuid:{U}"',
              '"not-a-uuid"', '"abc"', '""', "5", "null", "true", "[]", "{}", f'"{U[:-1]}"', f'"{U}0"',
              f'"{U[:8]}_{U[9:]}"', '"0a5e0000-0000-4000-8000-00000000000g"', "1.5"]
JSON_OTHERS = ["null", "true", "false", "0", "1", "1.5", "-2", "[]", "{}", '["a"]', '{"a":"b"}', "1e400",
               "NaN", "-Infinity", "123456789012345678901234567890", '"\\ud800"']


def json_text(s):
    return json.dumps(s, ensure_ascii=rnd.random() < 0.5)


def field_values(kind):
    if kind == "text":
        return [json_text(t) for t in TEXT + LONG["text"]] + ["5", "1.5", "true", "null", "[]", "{}", '["x"]',
                                                               "-0", "1e2"]
    if kind == "int":
        return JSON_INTS
    if kind == "bool":
        return JSON_BOOLS
    if kind.startswith("literal:"):
        options = kind.split(":", 1)[1].split(",")
        near = [o.upper() for o in options] + [" " + options[0], options[0] + " ", options[0][:-1], "", "x",
                                                options[0] + "\u0000", options[-1] + options[0]]
        return [json_text(o) for o in options + near] + ["5", "1.5", "true", "null", "[]", "{}", f'["{options[0]}"]',
                                                         '{"' + options[0] + '":1}']
    return JSON_UUIDS


INVALID_JSON = ["", " ", "{", '{"a"', '{"a":', '{"a":1', '{"a":1,', '{"a":1,}', '{"a" 1}', "{a:1}", "{'a':1}",
                "[", "[1", "[1,", "[1,]", "[1 2]", '"abc', '"a\x01b"', '"a\\x"', '"a\\u12"', '"a\\u12g4"',
                '"\\u0041', '"\\ud800\\udc0g"', '"\\ud800\\u"', '"\\', "-", "-a", "01", "1.", "1.e5", "1e",
                "1e+", ".5", "+1", "nan", "infinity", "tru", "true1", "nul", "1 2", "{} x", '{"a":1}\x00',
                "\x0b{}", '{"a":\x0b1}', '{"é":"é😀"} x', '"😀" x', "[1,\n2,\n x]", '{"a":1 "b":2}',
                '{"a":[1,{"b":}]}', "\ufeff{}", "{}\ufeff", '{"a":"\t"}', "[" * 50 + "]" * 50, "[" * 3000,
                "{\r\n}", '{"a":-}', '{"a":--1}', '{"a":1.}', '{"a":1e}', '{"a":0x1}', '{"a":Infinity}',
                '{"a":-Infinity}', '{"a":NaN}', '{"a":1e999}', '{"a":"\\uD83D\\uDE00"}', '{"a":"\\uDE00"}',
                '{"a":"\\uD83Dx"}', '{"a":"\\uD83D\\u0041"}', '{"a":"\\u00e9\\n\\/\\b\\f\\r\\t\\"\\\\"}',
                '{"a":tRue}', "\u2028{}", "{}\n", "{}\t \r", '{"\\u0000":1}', "null", "[]", '"x"', "5", "1.5"]
CONTENT_TYPES = ["application/json", "application/json; charset=utf-8", "Application/JSON",
                 "application/vnd.api+json", " application/json ", "application/json;", "text/plain",
                 "application/x-www-form-urlencoded", "application/jsonx", "json", None, "application/*+json",
                 "application/merge-patch+json"]


def mutate(doc):
    t = list(doc)
    for _ in range(rnd.randint(1, 3)):
        op = rnd.randrange(3)
        i = rnd.randrange(len(t) + 1)
        if op == 0 and t:
            del t[min(i, len(t) - 1)]
        elif op == 1:
            t.insert(i, rnd.choice('{}[]",:0123456789.-+eE \t\n\\uatrfnlsx\x01é'))
        elif t:
            t[min(i, len(t) - 1)] = rnd.choice('{}[]",:01-. \\"')
    return "".join(t)


def body_cases(route):
    fields = MODELS[route]
    names = list(fields)
    docs = []
    # each field alone, with every value of its kind; the others absent, then present and valid
    valid = {"text": '"ok"', "int": "5", "bool": "true", "uuid": f'"{U}"'}
    valid.update({k: json.dumps(k.split(":", 1)[1].split(",")[0]) for k in fields.values() if k.startswith("literal:")})
    for name, kind in fields.items():
        for v in field_values(kind):
            docs.append("{" + f'"{name}":{v}' + "}")
            others = [f'"{n}":{valid[fields[n]]}' for n in names if n != name]
            docs.append("{" + ",".join(others + [f'"{name}":{v}']) + "}")
    # random objects: any subset of fields, any values, extra keys, duplicates, odd spacing
    for _ in range(250):
        pairs = []
        for name in rnd.sample(names, rnd.randint(0, len(names))):
            pairs.append((name, rnd.choice(field_values(fields[name]))))
        if rnd.random() < 0.3:
            pairs.append((rnd.choice(["extra", "x", names[0]]), rnd.choice(JSON_OTHERS)))
        rnd.shuffle(pairs)
        sep = rnd.choice([",", ", ", " ,\n"])
        docs.append("{" + sep.join(f'{json.dumps(k)}:{v}' for k, v in pairs) + "}")
    docs += JSON_OTHERS + INVALID_JSON
    seeds = list(docs)
    for _ in range(150):
        docs.append(mutate(rnd.choice(seeds)))
    cases = [(d, "application/json") for d in docs]
    for ct in CONTENT_TYPES:
        cases.append(('{"' + names[0] + '":' + valid[fields[names[0]]] + "}", ct))
        cases.append(("{bad", ct))
        cases.append(("", ct))
    return cases


MP = random.Random(20261221)  # its own stream: the other routes' cases stay as they were
STEP_BYTES = b"ISO-10303-21;\r\nHEADER;\r\nENDSEC;\r\nDATA;\r\nENDSEC;\r\nEND-ISO-10303-21;\r\n"


def multipart(boundary, parts, *, eol=b"\r\n", preamble=b"", epilogue=b"\r\n", close=True):
    """A multipart/form-data body: each part is (header lines, content)."""
    b = boundary.encode()
    out = preamble
    for headers, content in parts:
        out += b"--" + b + eol + b"".join(h + eol for h in headers) + eol + content + eol
    if close:
        out += b"--" + b + b"--" + epilogue
    else:
        out = out[: -len(eol)] if parts else out
    return out


def disposition(name=b"file", filename=b"a.step", form=b"form-data"):
    v = form + b'; name="' + name + b'"'
    if filename is not None:
        v += b'; filename="' + filename + b'"'
    return b"Content-Disposition: " + v


def multipart_cases():
    """(content type, body bytes) for POST /api/v1/upload/step-file: the shapes the front door reads itself (one
    `file` part, CRLF, a plain boundary) and the many it must leave to Python."""
    B = "XyZ-123_boundary'()+,./:=?"
    ct = f"multipart/form-data; boundary={B}"
    one = lambda **k: multipart(B, [([disposition(**k)], STEP_BYTES)])  # noqa: E731
    cases = []
    names = [b"a.step", b"Plate v2.STEP", b"", "W\u00e4rmetauscher \u2713.igs".encode(), b"part.SLDPRT", b"x" * 300 + b".stl",
             b"a;b.step", b'a\\"b.step', b"C:\\x\\a.step", b"\\\\srv\\a.step", b"%22.step", b"a=b.stl", b"bracket",
             b"model.zip", b"\xff\xfe.step", b"tab\there.step", b"\x7f.step", b" lead.step", b"trail.step ", b"a*b.stl",
             "\u65e5\u672c.STP".encode(), b"pump.prt.12", b"x.step\x00"]
    for n in names:
        cases.append((ct, one(filename=n)))
    contents = [b"", b"x", b"\r\n", b"--", b"\r\n--" + B.encode()[:5], b"\r\n--" + B.encode(), b"--" + B.encode(),
                b"--" + B.encode() + b"\r\n", bytes(range(256)), STEP_BYTES * 50, b"a\r\n--" + B.encode() + b"--",
                b"\r\n\r\n", b"\r"]
    for c in contents:
        cases.append((ct, multipart(B, [([disposition()], c)])))
    cd = disposition()
    shapes = [
        multipart(B, [([cd], STEP_BYTES)], eol=b"\n"),
        multipart(B, [([cd], STEP_BYTES)], epilogue=b""),
        multipart(B, [([cd], STEP_BYTES)], epilogue=b"junk"),
        multipart(B, [([cd], STEP_BYTES)], epilogue=b"\r\n\r\n"),
        multipart(B, [([cd], STEP_BYTES)], preamble=b"junk\r\n"),
        multipart(B, [([cd], STEP_BYTES)], preamble=b"\r\n"),
        multipart(B, [([cd], STEP_BYTES)], close=False),
        multipart(B, [([cd.lower()], STEP_BYTES)]),
        multipart(B, [([cd.upper().replace(b"FORM-DATA", b"form-data").replace(b"NAME", b"name")
                        .replace(b"FILENAME", b"filename").replace(b'"FILE"', b'"file"').replace(b'"A.STEP"', b'"a.step"')],
                       STEP_BYTES)]),
        multipart(B, [([cd, b"Content-Type: application/octet-stream"], STEP_BYTES)]),
        multipart(B, [([b"Content-Type: model/step", cd], STEP_BYTES)]),
        multipart(B, [([cd, b"Content-Type: a", b"Content-Type: b"], STEP_BYTES)]),
        multipart(B, [([cd, b"X-Foo: bar"], STEP_BYTES)]),
        multipart(B, [([cd, cd], STEP_BYTES)]),
        multipart(B, [([cd, disposition(filename=b"other.stl")], STEP_BYTES)]),
        multipart(B, [([], STEP_BYTES)]),
        multipart(B, [([disposition(name=b"parts")], STEP_BYTES)]),
        multipart(B, [([disposition(name=b"other")], STEP_BYTES)]),
        multipart(B, [([disposition(name=b"File")], STEP_BYTES)]),
        multipart(B, [([disposition(name=b"file", filename=None)], STEP_BYTES)]),
        multipart(B, [([disposition(name=b"other", filename=None)], b"hello")]),
        multipart(B, [([cd], STEP_BYTES), ([disposition(filename=b"b.stl")], b"solid")]),
        multipart(B, [([cd], STEP_BYTES), ([disposition(name=b"parts", filename=b"b.step")], STEP_BYTES)]),
        multipart(B, [([cd], STEP_BYTES), ([disposition(name=b"note", filename=None)], b"hi")]),
        multipart(B, [([disposition(name=b"note", filename=None)], b"hi"), ([cd], STEP_BYTES)]),
        multipart(B, [([disposition(name=b"other", filename=b"o.step")], b"x"), ([cd], STEP_BYTES)]),
        multipart(B, []),
        b"",
        b"--" + B.encode() + b"--\r\n",
        multipart(B, [([b"Content-Disposition: form-data; filename=\"a.step\"; name=\"file\""], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data;name=\"file\";filename=\"a.step\""], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data;  name=\"file\"; filename=\"a.step\""], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition:form-data; name=\"file\"; filename=\"a.step\""], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition:  form-data; name=\"file\"; filename=\"a.step\""], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=\"file\"; filename=\"a.step\" "], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=file; filename=a.step"], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=\"file\"; filename*=UTF-8''a.step"], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=\"file\"; filename=\"a.step\"; filename*=UTF-8''b.stl"],
                       STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=\"file\"; filename=\"a.step\"; size=3"], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=\"file\"; filename=\"a.step\"; filename=\"b.stl\""],
                       STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; NAME=\"file\"; FILENAME=\"a.step\""], STEP_BYTES)]),
        multipart(B, [([disposition(form=b"attachment")], STEP_BYTES)]),
        multipart(B, [([disposition(form=b"")], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=\"file\"; filename=\"a.step"], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=\"fi;le\"; filename=\"a.step\""], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition: form-data; name=\"file\"; filename=\"a.step\"\tx"], STEP_BYTES)]),
        multipart(B, [([b" Content-Disposition: form-data; name=\"file\"; filename=\"a.step\""], STEP_BYTES)]),
        multipart(B, [([b"Content-Disposition : form-data; name=\"file\"; filename=\"a.step\""], STEP_BYTES)]),
        multipart(B, [([cd, b"Content-Type:"], STEP_BYTES)]),
        multipart(B, [([cd, b"Content-Type: \xe9"], STEP_BYTES)]),
        multipart(B, [([cd + b"\r\n folded"], STEP_BYTES)]),
    ]
    for body in shapes:
        cases.append((ct, body))
    good = one()
    for c in (None, "", "multipart/form-data", f"multipart/form-data; boundary={B}x", f'multipart/form-data; boundary="{B}"',
              f"multipart/form-data; BOUNDARY={B}", f"multipart/form-data;boundary={B}", f"multipart/form-data ;  boundary = {B}",
              f"Multipart/Form-Data; boundary={B}", "MULTIPART/FORM-DATA", f"multipart/form-data; boundary={B}; charset=utf-8",
              f"multipart/form-data; charset=latin-1; boundary={B}", f"multipart/form-data; boundary={B}; boundary=other",
              "multipart/form-data; boundary=", f"multipart/form-data; boundary*={B}", f"multipart/mixed; boundary={B}",
              "application/json", "application/json; charset=utf-8", "text/plain", "application/octet-stream",
              "application/x-www-form-urlencoded", "application/x-www-form-urlencoded; charset=utf-8",
              f"a=b; boundary={B}", f"multipart/form-data; x; boundary={B}", " multipart/form-data", "Application/JSON",
              f"multipart/form-data, boundary={B}", f'multipart/form-data; boundary="{B}', "image/png; q=1", ";"):
        cases.append((c, good))
    cases.append(("application/x-www-form-urlencoded", b"file=abc"))
    cases.append(("application/json", b'{"file": "a.step"}'))
    cases.append((None, b""))
    cases.append(("text/plain", b""))
    # another boundary, and a boundary that is a single character
    for b2 in ("a", "----WebKitFormBoundary7MA4YWxkTrZu0gW", "x" * 70, "x" * 71, "with space", "-", "a\tb"):
        cases.append((f"multipart/form-data; boundary={b2}", multipart(b2, [([disposition()], STEP_BYTES)])))
    seeds = [body for c, body in cases if c == ct and body]
    for _ in range(400):
        t = bytearray(MP.choice(seeds))
        for _ in range(MP.randint(1, 3)):
            i = MP.randrange(len(t) + 1)
            op = MP.randrange(3)
            if op == 0 and t:
                del t[min(i, len(t) - 1)]
            elif op == 1:
                t.insert(i, MP.choice(b'\r\n-;="\\ :aZ\x00\xe9' + B.encode()))
            elif t:
                t[min(i, len(t) - 1)] = MP.choice(b'\r\n-;=" ')
        cases.append((ct, bytes(t)))
    return cases


CR = random.Random(20261225)  # the confirm form's own stream: the other routes' cases stay as they were
CONFIRM = "POST /api/v1/geometry/{session_id}/check/confirm"
FLOAT_TEXT = ["", "0", "1.5", " 2 ", "\u00a03", "1_0", "1__0", "_1", "1_", "1_e5", "1e_5", "1._5", "0x1", "inf", "-inf",
              "+inf", "Infinity", "INF", "nan", "NaN", "-nan", "+nan", "1e400", "-1e400", "-0", "-0.0", ".5", "5.", ".", "e5",
              "1e", "1e+", "1,5", "\u0661", "\uff15", "1 0", "\t1\n", "\x1c1", "\u20281", "1\x00", "+1", "++1", "1e-400",
              "4.9e-324", "123456789012345678901234567890", "0.1", "1_000.000_1", "infinity", "inFinity", "nanx", "true",
              "None", " 1_0 ", "1_0.5", "0.000_1", "-1", "-0.5", "1e5", "+.5", "5_", "1.5e3_0", "0b1", "1j", "\u30001"]
JSON_FLOATS = ["0", "1", "-1", "2", "1.5", "-2.5", "1e308", "-1e308", "1E2", "0.0", "-0.0", "123456789012345678901234567890",
               "1" * 309, "1" * 330, "-" + "1" * 330, "4.9e-324", "2.5e-7", "1e16", "9007199254740993", "0.1", "100",
               "true", "false", "null", "[]", "{}", "[1]", '{"a":1}', "18446744073709551616", "9223372036854775808"]


def float_values():
    return JSON_FLOATS + [json.dumps(t) for t in FLOAT_TEXT]


def float_list_values():
    out = ["[]", "[1, 2, 3]", "[1.5, -2, 0]", '["1", " 2", "3_0"]', "[true, false, 1]", "[null]", '[1, "x", 3]',
           '[[1]]', '[{"a":1}]', '"1,2,3"', '{"0": 1}', "5", "null", '[1, "nan", 3]', '["inf", 0, 0]', "[0, 0, 0]",
           "[3, 4, 0]", "[1e308, 1e308, 0]", '[1, "0x1", "y"]', "[" + "1," * 400 + "1]"]
    for _ in range(40):
        out.append("[" + ", ".join(CR.choice(float_values()) for _ in range(CR.randint(0, 4))) + "]")
    return out


OPENING_POOL = {
    "id": ["0", "1", "-3", "2.0", "2.5", '"4"', '" 5 "', "true", "null", '"x"', "[]", "123456789012345678901234567890"],
    "name": ['"inlet"', '"a"', '""', '"' + "x" * 40 + '"', '"' + "x" * 41 + '"', '"' + "\u00e9" * 41 + '"', "5", "null",
             '"in\u0000let"', '"Outlet A"', "[]"],
    "role": ['"inlet"', '"outlet"', '"not_an_opening"', '"Inlet"', '"door"', "null", "1", '""'],
    "centroid_mm": None, "normal": None,
    "diameter_mm": None, "width_mm": None, "height_mm": None, "inner_diameter_mm": None, "flow_area_mm2": None,
}
ADD_POOL = ['{"centroid_mm": [12.5, 0, 40], "normal": [0, 0, 1], "shape": "circle", "diameter_mm": 18, "kind": "hole"}',
            '{"centroid_mm": [1, 2, 3], "centroid_m": [0.001, 0.002, 0.003], "shape": "' + "s" * 25 + '", "kind": 4, '
            '"width_mm": -3, "height_mm": true, "diameter_mm": 0, "flow_area_mm2": 12, "inner_diameter_mm": 2.5, "normal": [0, 1]}',
            '{"diameter_mm": 5}', '{}', '{"centroid_mm": [1, "2", 3]}', '{"centroid_mm": [1e308, 0, 0], "diameter_mm": 9223372036854775808}',
            '{"centroid_mm": [1, 2, 3], "diameter_mm": 18446744073709551616}', '{"centroid_mm": [true, 2, 3]}',
            '{"centroid_mm": [1, 2]}', '{"centroid_mm": [1, 2, 3, 4]}', '{"centroid_mm": [0, 0, 0], "shape": "\u00e9' + "x" * 30 + '"}',
            '{"centroid_mm": [1.5, -2, 3], "width_mm": 2.5, "height_mm": 1e-300, "colour": "red", "$num": 3}',
            '{"centroid_mm": [1, 2, 3], "shape": null, "kind": ["a"]}', '"here"', "[]", "null", "5",
            '{"centroid_mm": [1, 2, 3], "normal": [1, 2, 123456789012345678901234567890]}']
EDIT_POOL = {
    "id": ["1", "0", "-1", "3.0", "3.5", '"2"', "true", "false", "null", '"x"', "9223372036854775808"],
    "name": ['"vent"', '""', "null", '"' + "n" * 41 + '"', '"' + "\u00e9" * 40 + '"', "7", '" Outlet A "'],
    "role": ['"inlet"', '"outlet"', '"not_an_opening"', '"sideways"', "null", "1"],
    "gone": ["true", "false", "1", "0", '"true"', '"no"', "2", "null", "1.0"],
    "add": ADD_POOL,
}


def obj(pool, extra_values):
    pairs = []
    for k in CR.sample(list(pool), CR.randint(0, len(pool))):
        vals = pool[k]
        pairs.append((k, CR.choice(vals if vals is not None else extra_values(k))))
    if CR.random() < 0.15:
        pairs.append((CR.choice(["extra", "$x", "_sa"]), CR.choice(JSON_OTHERS)))
    CR.shuffle(pairs)
    return "{" + ", ".join(f"{json.dumps(k)}: {v}" for k, v in pairs) + "}"


def opening():
    if CR.random() < 0.4:
        good = {"id": str(CR.randint(0, 5)), "name": json.dumps(f"port {CR.randint(0, 9)}"), "role": '"inlet"'}
        for k in CR.sample(["centroid_mm", "normal", "diameter_mm", "inner_diameter_mm", "flow_area_mm2"], CR.randint(0, 3)):
            good[k] = CR.choice(float_list_values()) if k in ("centroid_mm", "normal") else CR.choice(float_values())
        return "{" + ", ".join(f'"{k}": {v}' for k, v in good.items()) + "}"
    if CR.random() < 0.1:
        return CR.choice(["1", '"a"', "[1]", "null", "true"])
    return obj(OPENING_POOL, lambda k: float_list_values() if k in ("centroid_mm", "normal") else float_values())


def edit():
    if CR.random() < 0.4:
        e = {"id": str(CR.randint(1, 9))}
        for k in CR.sample(["name", "role", "gone", "add"], CR.randint(0, 3)):
            e[k] = CR.choice(EDIT_POOL[k])
        return "{" + ", ".join(f'"{k}": {v}' for k, v in e.items()) + "}"
    if CR.random() < 0.1:
        return CR.choice(["1", '"a"', "[]", "null"])
    return obj(EDIT_POOL, lambda k: [])


def listed(make, lo=0, hi=4):
    return "[" + ", ".join(make() for _ in range(CR.randint(lo, hi))) + "]"


EXTENTS = ['{"upstream": 5, "downstream": 10}', '{"upstream": "5", "lateral": 1.5}', '{"up": 1}', '{"upstream": -1}',
           '{"upstream": 0}', '{"upstream": "x", "zz": 1}', '{"upstream": -1, "zz": 1}', '{"zz": 1, "10": 2, "\u00e9": 3}',
           '{"upstream": "nan"}', '{"upstream": "inf"}', '{"upstream": true}', '{"upstream": null}', '{}', "[]", '"x"',
           "5", "null", '{"vertical": 1e308, "downstream": "1e309"}', '{"lateral": 123456789012345678901234567890}',
           '{"upstream": 1, "upstream": -2}', '{"downstream": [1]}']
LITERALS = {
    "input_kind": ["body-surface", "fluid-domain", "solid-body", "solid-assembly"], "flow": ["internal", "external"],
    "detail": ["draft", "standard", "max"], "flow_axis": ["+x", "-x", "+y", "-y", "+z", "-z", "unknown"],
    "up_axis": ["+z", "-z", "+y", "-y", "+x", "-x"], "unit": ["mm", "cm", "m", "in"],
    "repair_goal": ["meshing", "standalone", "off"],
}
TEXTS = ["part", "setup_said", "check_said", "unit_fixed_reason", "openings_reason", "check_mode", "clean_summary",
         "parts_summary", "joints_summary", "gap_summary", "fea_mesh_as", "fea_mesh_as_picked", "mesh_as_summary",
         "fea_mix_summary", "leaks_summary"]
BOOLS = ["reference_length_typed", "grounded", "air_region", "unit_fixed", "parts_apart", "joined_by_rule",
         "repair_auto_accept", "amend"]
FLOATS_ONE = ["reference_length_mm", "scale_to_m", "fea_shell_thickness_mm", "close_leaks_mm"]


def confirm_values(name):
    if name in LITERALS:
        o = LITERALS[name]
        return [json.dumps(x) for x in o] + [json.dumps(o[0].upper()), json.dumps(" " + o[0]), '""', "5", "null", "[]",
                                             "true", json.dumps(o[-1] + o[0])]
    if name in TEXTS:
        cap = 80 if name == "part" else 4000
        return [json.dumps(t, ensure_ascii=CR.random() < 0.5) for t in TEXT] + [json.dumps("x" * cap), json.dumps("x" * (cap + 1)),
                                               json.dumps("\u00e9" * (cap + 1)), "5", "null", "true", "[]"]
    if name in BOOLS:
        return JSON_BOOLS
    if name in FLOATS_ONE:
        return float_values()
    if name in ("seed_point_mm", "size_mm"):
        return float_list_values()
    if name == "regions":
        return ['["a", "b"]', "[]", '["a", 1]', '[null]', '"a"', "null", '[" "]', '["\u00e9", ""]', '[["a"]]', "{}"]
    if name == "bodies":
        return JSON_INTS
    if name == "extents":
        return EXTENTS
    if name == "openings":
        return ["[]", "null", '"x"', "{}", "5"] + [listed(opening) for _ in range(40)]
    if name == "opening_edits":
        out = ["[]", "null", '"inlet"', "{}"] + [listed(edit) for _ in range(40)]
        for n in (199, 200, 201, 250):
            out.append("[" + ", ".join(['{"id": 1, "role": "inlet"}'] * n) + "]")
            out.append("[" + ", ".join(['{"id": 0}'] * n) + "]")
        out.append("[" + ", ".join(['{"id": 1}'] * 150 + ['{"id": 2, "add": {"centroid_mm": [1, 2, 3], '
                                                         '"diameter_mm": 18446744073709551616}}'] * 60) + "]")
        out.append("[" + ", ".join(['{"id": 1}'] * 205 + ['{"id": 2, "add": {"centroid_mm": [1, 2, 3], '
                                                         '"diameter_mm": 18446744073709551616}}']) + "]")
        return out
    raise KeyError(name)


CONFIRM_FIELDS = ["input_kind", "flow", "detail", "openings", "opening_edits", "seed_point_mm", "size_mm", "part",
                  "flow_axis", "reference_length_mm", "reference_length_typed", "extents", "grounded", "air_region",
                  "setup_said", "check_said", "up_axis", "scale_to_m", "unit", "unit_fixed", "unit_fixed_reason",
                  "regions", "openings_reason", "check_mode", "bodies", "clean_summary", "parts_summary",
                  "joints_summary", "parts_apart", "joined_by_rule", "gap_summary", "fea_mesh_as", "fea_mesh_as_picked",
                  "mesh_as_summary", "fea_mix_summary", "fea_shell_thickness_mm", "close_leaks_mm", "leaks_summary",
                  "repair_goal", "repair_auto_accept", "amend"]


def drawn_bodies():
    """The confirmation ports' own form inputs (as rust/tools/check_confirm.sh draws them), as JSON text."""
    out = []
    for path, fn in (("rust/confirm-scale-rs/inputs.jsonl", "confirmed_unit_form"),
                     ("rust/confirmation-words-rs/inputs.jsonl", "confirmation_message_data")):
        for line in open(path):
            d = json.loads(line)
            if d.get("fn") == fn and d.get("args") and isinstance(d["args"][0], dict):
                text = json.dumps(d["args"][0])
                if "$" not in text:
                    out.append(text)
    return out


def confirm_cases():
    cases = []
    for name in CONFIRM_FIELDS:
        for v in confirm_values(name):
            cases.append("{" + f'"{name}": {v}' + "}")
    for _ in range(600):
        names = CR.sample(CONFIRM_FIELDS, CR.randint(0, 8))
        cases.append("{" + ", ".join(f'"{n}": {CR.choice(confirm_values(n))}' for n in names) + "}")
    bodies = drawn_bodies()
    for b in CR.sample(bodies, min(len(bodies), 400)):
        cases.append(b)
        d = json.loads(b)
        for n in CR.sample(CONFIRM_FIELDS, CR.randint(1, 3)):
            d[n] = "__V__" + n
        t = json.dumps(d)
        for n in CONFIRM_FIELDS:
            t = t.replace(f'"__V__{n}"', CR.choice(confirm_values(n)))
        cases.append(t)
    cases += JSON_OTHERS + ["", "{}", "[]", '"x"', "null", "{bad", '{"openings": [1], "flow": "x"}']
    out = [(c, "application/json") for c in cases]
    for ct in CONTENT_TYPES:
        out.append(('{"flow": "internal"}', ct))
        out.append(("", ct))
    return out


def path_for(route, i="1"):
    return ROUTES[route].replace("{u}", U).replace("{j}", "job-1").replace("{i}", i)


async def main(dest):
    cases = []

    async def judge(route, raw_path, raw_query, content_type, body):
        _current[0] = route
        method = route.split(" ", 1)[0]
        status, text = await call(method, raw_path, raw_query, content_type, body.encode("utf-8", "surrogatepass"))
        case = {"route": route, "path": raw_path, "query": raw_query, "content_type": content_type,
                "body": body, "status": status}
        if status == 200:
            case["values"] = json.loads(text)["values"]
        else:
            case["text"] = text
        cases.append(case)

    int_queries = {
        "GET /api/v1/projects": ["limit"], "GET /api/v1/simulation": ["limit"],
        "GET /api/v1/credits/history": ["limit"], "GET /api/v1/api-keys": ["limit"],
        "GET /api/v1/admin/ops/activity": ["limit"], "GET /api/v1/admin/ops/organizations": ["limit"],
        "GET /api/v1/admin/ops/jobs/{job_id}/run-log": ["after", "limit"],
        "GET /api/v1/admin/billing/organizations": ["limit"], "GET /api/v1/admin/billing/usage": ["months"],
        "GET /api/v1/admin/billing/organizations/{organization_id}/ledger": ["limit"],
        "GET /api/v1/admin/billing/organizations/{organization_id}/invoices": ["limit"],
        "POST /api/v1/admin/billing/meter/sweep": ["limit"],
    }
    for route, ints in int_queries.items():
        texts = ["cursor"] if route in ("GET /api/v1/simulation", "GET /api/v1/credits/history",
                                        "GET /api/v1/api-keys") else []
        for q in query_cases(ints, (), texts):
            await judge(route, path_for(route), q, None, "")
    for q in query_cases(["limit", "offset"], ["unassigned"], ["status", "operator"]):
        await judge("GET /api/v1/admin/repair/queue", path_for("GET /api/v1/admin/repair/queue"), q, None, "")
    for q in query_cases([], [], ["check"]):
        await judge("GET /api/v1/simulation/{job_id}/signoff.html",
                    path_for("GET /api/v1/simulation/{job_id}/signoff.html"), q, None, "")
    # path integers (and the part id before them, refused by its dependency first)
    for route in ("GET /api/v1/parts/{sid}/builds/{n}", "GET /api/v1/parts/{sid}/builds/{n}/graph",
                  "GET /api/v1/parts/{sid}/builds/{n}/stage-views/{build_id}/{name}",
                  "GET /api/v1/parts/{sid}/studies/{study_id}/builds/{build}/pictures/{name}"):
        for v in int_values():
            raw = quote(v, safe="")
            if not raw or "/" in v:
                continue
            await judge(route, path_for(route, raw), "", None, "")
            await judge(route, path_for(route, raw).replace(U, "not-a-uuid"), "", None, "")
            await judge(route, path_for(route, raw), "x=1&n=2", None, "")
    # the builds' text queries, around each one's max_length (counted in code points)
    for route, name, cap in (("GET /api/v1/parts/{sid}/builds/{n}/histogram", "measure", 64),
                             ("GET /api/v1/parts/{sid}/builds/{n}/details", "vs", 4000),
                             ("GET /api/v1/parts/{sid}/builds/{n}/quality", "metric", 64)):
        for q in query_cases([], [], [name]):
            await judge(route, path_for(route), q, None, "")
        for k in (cap - 1, cap, cap + 1):
            for ch in ("x", "é", "😀", "1,"):
                await judge(route, path_for(route), f"{name}={quote(ch * k, safe='')}", None, "")
    signoff = "GET /api/v1/simulation/{job_id}/signoff.html"
    await judge(signoff, path_for(signoff).replace(U, "nope"), "", None, "")
    await judge(signoff, path_for(signoff).replace(U, "nope"), "check=x", None, "")
    for route in MODELS:
        for body, ct in body_cases(route):
            await judge(route, path_for(route), "", ct, body)
        if "{u}" in ROUTES[route]:
            # the path's id refused: listed before the body's errors, after a body that is no JSON
            name = next(iter(MODELS[route]))
            for bad_id in ("nope", U[:-1], U.upper(), "{" + U + "}"):
                for body, ct in ((f'{{"{name}":5}}', "application/json"), ("{bad", "application/json"),
                                 (f'{{"{name}":"x"}}', "application/json"), ("", None), ("null", "application/json"),
                                 ("[1]", "application/json"), ("{}", "application/json")):
                    await judge(route, path_for(route).replace(U, bad_id), "", ct, body)
    for body, ct in confirm_cases():
        await judge(CONFIRM, path_for(CONFIRM), "", ct, body)
    for bad_id in ("nope", U[:-1], U.upper(), "{" + U + "}", "%20" + U):
        for body, ct in (('{"flow": 5}', "application/json"), ("{bad", "application/json"), ('{"flow": "internal"}',
                         "application/json"), ("", None), ("null", "application/json"), ('{"openings": [{}]}',
                         "application/json")):
            await judge(CONFIRM, path_for(CONFIRM).replace(U, bad_id), "", ct, body)
    run = "POST /api/v1/simulation/{job_id}/review/run"
    for bad_id in (U, "nope", U[:-1], U.upper(), U.replace("-", ""), "{" + U + "}", "urn:uuid:" + U, "%20" + U):
        for body, ct in (("", None), ("{bad", "application/json"), ('{"a":1}', "application/json"), ("x", "text/plain")):
            await judge(run, path_for(run).replace(U, bad_id), "", ct, body)
    step_file, mp_cases = "POST /api/v1/upload/step-file", []
    for content_type, body in multipart_cases():
        _current[0] = step_file
        status, text = await call("POST", ROUTES[step_file], "", content_type, body)
        case = {"route": step_file, "content_type": content_type, "body_b64": base64.b64encode(body).decode(),
                "status": status}
        if status == 200:
            case["values"] = json.loads(text)["values"]
        else:
            case["text"] = text
        mp_cases.append(case)
    mp_dest = dest[:-5] + "-multipart.json" if dest.endswith(".json") else dest + "-multipart"
    json.dump(mp_cases, open(mp_dest, "w"), ensure_ascii=False)
    by_mp = {}
    for c in mp_cases:
        by_mp[c["status"]] = by_mp.get(c["status"], 0) + 1
    print(len(mp_cases), "multipart cases judged:", ", ".join(f"{k}: {v}" for k, v in sorted(by_mp.items())))
    json.dump(cases, open(dest, "w"), ensure_ascii=False)
    by = {}
    for c in cases:
        by[c["status"]] = by.get(c["status"], 0) + 1
    print(len(cases), "cases judged:", ", ".join(f"{k}: {v}" for k, v in sorted(by.items())))


asyncio.run(main(sys.argv[1]))
