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
import json
import random
import sys
import uuid
from urllib.parse import quote, unquote

sys.path.insert(0, "src")

import fastapi.routing  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.responses import Response  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from meshpipeline.api.auth import router as auth_router  # noqa: E402
from meshpipeline.api.v1.router import router  # noqa: E402

# the routes whose 422s the Rust validator answers, as rust/app/src/validation.rs names them
ROUTES = {
    "GET /api/v1/projects": "/api/v1/projects",
    "PATCH /api/v1/projects/{session_id}": "/api/v1/projects/{u}",
    "GET /api/v1/chat": "/api/v1/chat",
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
        "GET /api/v1/projects": ["limit"], "GET /api/v1/chat": ["limit"], "GET /api/v1/simulation": ["limit"],
        "GET /api/v1/credits/history": ["limit"], "GET /api/v1/api-keys": ["limit"],
        "GET /api/v1/admin/ops/activity": ["limit"], "GET /api/v1/admin/ops/organizations": ["limit"],
        "GET /api/v1/admin/ops/jobs/{job_id}/run-log": ["after", "limit"],
        "GET /api/v1/admin/billing/organizations": ["limit"], "GET /api/v1/admin/billing/usage": ["months"],
        "GET /api/v1/admin/billing/organizations/{organization_id}/ledger": ["limit"],
        "GET /api/v1/admin/billing/organizations/{organization_id}/invoices": ["limit"],
        "POST /api/v1/admin/billing/meter/sweep": ["limit"],
    }
    for route, ints in int_queries.items():
        texts = ["cursor"] if route in ("GET /api/v1/chat", "GET /api/v1/simulation", "GET /api/v1/credits/history",
                                        "GET /api/v1/api-keys") else []
        for q in query_cases(ints, (), texts):
            await judge(route, path_for(route), q, None, "")
    for q in query_cases(["limit", "offset"], ["unassigned"], ["status", "operator"]):
        await judge("GET /api/v1/admin/repair/queue", path_for("GET /api/v1/admin/repair/queue"), q, None, "")
    for q in query_cases([], [], ["check"]):
        await judge("GET /api/v1/simulation/{job_id}/signoff.html",
                    path_for("GET /api/v1/simulation/{job_id}/signoff.html"), q, None, "")
    # path integers (and the part id before them, refused by its dependency first)
    for route in ("GET /api/v1/parts/{sid}/builds/{n}",
                  "GET /api/v1/parts/{sid}/studies/{study_id}/builds/{build}/pictures/{name}"):
        for v in int_values():
            raw = quote(v, safe="")
            if not raw or "/" in v:
                continue
            await judge(route, path_for(route, raw), "", None, "")
            await judge(route, path_for(route, raw).replace(U, "not-a-uuid"), "", None, "")
            await judge(route, path_for(route, raw), "x=1&n=2", None, "")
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
    run = "POST /api/v1/simulation/{job_id}/review/run"
    for bad_id in (U, "nope", U[:-1], U.upper(), U.replace("-", ""), "{" + U + "}", "urn:uuid:" + U, "%20" + U):
        for body, ct in (("", None), ("{bad", "application/json"), ('{"a":1}', "application/json"), ("x", "text/plain")):
            await judge(run, path_for(run).replace(U, bad_id), "", ct, body)
    json.dump(cases, open(dest, "w"), ensure_ascii=False)
    by = {}
    for c in cases:
        by[c["status"]] = by.get(c["status"], 0) + 1
    print(len(cases), "cases judged:", ", ".join(f"{k}: {v}" for k, v in sorted(by.items())))


asyncio.run(main(sys.argv[1]))
