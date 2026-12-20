"""Generate `rust-anything app record --http --inputs` lines from the API's OpenAPI description.

Usage: python3 -I rust/tools/http_inputs.py openapi.json > rust/app-cases/http-inputs.jsonl

Every operation gets: a call with typed path/query values and a minimal valid body built from its
request schema; a call with an empty body (validation errors are part of the contract, ADR-002);
and, for routes with an id in the path, a call with a malformed id. All calls carry the local
identity header (`X-User-Id`), which the API accepts when MESH_API_KEY is unset.
Values are made up (example.com addresses): recordings are committed.
"""
from __future__ import annotations

import json
import re
import sys

USER = "recorder-user"
SAMPLE_UUID = "00000000-0000-4000-8000-000000000001"


def resolve(schema: dict, spec: dict, depth: int = 0) -> dict:
    while "$ref" in schema and depth < 20:
        name = schema["$ref"].rsplit("/", 1)[-1]
        schema = spec["components"]["schemas"][name]
        depth += 1
    return schema


def sample(schema: dict, spec: dict, name: str = "", depth: int = 0):
    """A small value that satisfies `schema` (required fields only)."""
    schema = resolve(schema or {}, spec)
    if depth > 6:
        return None
    if "default" in schema:
        return schema["default"]
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            options = [resolve(o, spec) for o in schema[key]]
            options = [o for o in options if o.get("type") != "null"] or options
            return sample(options[0], spec, name, depth + 1)
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {k: sample(v, spec, k, depth + 1) for k, v in props.items() if k in schema.get("required", [])}
    if t == "array":
        return []
    if t == "integer":
        return max(1, int(schema.get("minimum", 1)))
    if t == "number":
        return float(schema.get("minimum", 1.0)) or 1.0
    if t == "boolean":
        return False
    fmt = schema.get("format", "")
    if fmt == "uuid" or name.endswith("_id") or name == "id":
        return SAMPLE_UUID
    if fmt == "email" or "email" in name:
        return "recorder@example.com"
    if fmt == "date-time":
        return "2026-01-01T00:00:00Z"
    if fmt in ("uri", "url") or name.endswith("url"):
        return "https://example.com/x"
    min_len = int(schema.get("minLength", 0))
    return "x" * max(min_len, 1) if min_len else "sample"


def main() -> None:
    spec = json.load(open(sys.argv[1]))
    out = []
    for path, item in sorted(spec["paths"].items()):
        for method, op in sorted(item.items()):
            if method not in ("get", "post", "put", "patch", "delete"):
                continue
            params = op.get("parameters", []) + item.get("parameters", [])
            concrete, query = path, []
            has_id = False
            for p in params:
                p = resolve(p, spec)
                value = sample(p.get("schema", {}), spec, p["name"])
                if p["in"] == "path":
                    has_id = True
                    concrete = concrete.replace("{" + p["name"] + "}", str(value))
                elif p["in"] == "query" and p.get("required"):
                    query.append(f"{p['name']}={value}")
            target = concrete + ("?" + "&".join(query) if query else "")
            headers = {"X-User-Id": USER}
            base = re.sub(r"[^a-z0-9]+", "-", f"{method}-{path}".lower()).strip("-")
            body_schema = (op.get("requestBody", {}).get("content", {}).get("application/json", {}) or {}).get("schema")
            line = {"name": base, "method": method.upper(), "path": target, "headers": headers}
            if body_schema is not None:
                line["headers"] = {**headers, "Content-Type": "application/json"}
                line["body"] = json.dumps(sample(body_schema, spec))
                out.append(line)
                out.append({**line, "name": base + "-empty-body", "body": "{}"})
            else:
                out.append(line)
            if has_id:
                bad = re.sub(r"\{[^}]+\}", "not-an-id", path)
                out.append({**line, "name": base + "-bad-id", "path": bad})
    for line in out:
        print(json.dumps(line))


if __name__ == "__main__":
    main()
