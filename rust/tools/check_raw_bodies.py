"""Number text as written, Python API against the Rust front door. The recorder compares numbers by value,
so `1e-05` and `0.00001` pass it; a client that reads the text (or a hash of the body) sees them differ.
This reads the same deterministic routes from both servers, keeps every number's literal text, ignores
key order (ADR-002), masks what is minted per request, and requires the rest to be identical.

Usage: python3 rust/tools/check_raw_bodies.py <python-port> <front-door-port>   (exit 0 when they agree)
"""
import json
import re
import sys
import urllib.request

USER = {"X-User-Id": "recorder-user"}
ADMIN = {"X-User-Id": "recorder-user", "X-Admin-Key": "recording-admin-key-example"}
S1 = "0a5e0000-0000-4000-8000-000000000001"
J1 = "0a10b000-0000-4000-8000-000000000001"
ROUTES = [
    ("/health", USER), ("/api/v1/client-config", USER), ("/api/v1/projects", USER), ("/api/v1/simulation", USER),
    ("/api/v1/credits", USER), ("/api/v1/credits/history", USER), ("/api/v1/organization", USER),
    ("/api/v1/billing", USER), ("/api/v1/billing/plans", USER), ("/api/v1/account/export", USER),
    (f"/api/v1/parts/{S1}/versions", USER), ("/api/v1/versions/v-wing-1-1/diff", USER),
    (f"/api/v1/parts/{S1}/builds", USER), (f"/api/v1/parts/{S1}/builds/1", USER),
    ("/api/v1/admin/billing/plans", ADMIN), ("/api/v1/admin/billing/usage", ADMIN),
    ("/api/v1/admin/ops/organizations", ADMIN), ("/api/v1/admin/repair/throughput", ADMIN),
    ("/api/v1/admin/repair/queue", ADMIN), ("/api/v1/admin/repair/jobs/0ac7e000-0000-4000-8000-000000000002", ADMIN),
    (f"/api/v1/admin/ops/jobs/{J1}/run-log", ADMIN),
    (f"/api/v1/simulation/{J1}", USER), ("/api/v1/simulation/0a10b000-0000-4000-8000-000000000002", USER),
    ("/api/v1/simulation/0a10b000-0000-4000-8000-000000000008", USER),
    ("/api/v1/simulation/0a10b000-0000-4000-8000-000000000011", USER),
    (f"/api/v1/simulation/{J1}/surface", USER),
    ("/api/v1/simulation/0a10b000-0000-4000-8000-000000000002/repair/surfaces", USER),
    ("/api/v1/simulation/0a10b000-0000-4000-8000-000000000006/repair/report.json", USER),
]
MINTED = re.compile(r'"(generated_at|download_url|url|ticket|expires_at)":"[^"]*"')
# a signed link's own text: its date and signature are minted per request
SIGNED = re.compile(r"(X-Amz-Date=|X-Amz-Signature=|X-Amz-Credential=minioadmin%2F)[0-9A-Za-z]+")


def canonical(text: str) -> str:
    # numbers as their literal text; keys sorted; per-request values masked
    value = json.loads(text, parse_float=lambda s: f"<num {s}>", parse_int=lambda s: f"<num {s}>")
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return SIGNED.sub(r"\1[..]", MINTED.sub(r'"\1":"[..]"', text))


def get(port: int, path: str, headers: dict) -> tuple[int, str]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def main(py: int, rs: int) -> int:
    bad = 0
    for path, headers in ROUTES:
        (s1, b1), (s2, b2) = get(py, path, headers), get(rs, path, headers)
        same = s1 == s2 and canonical(b1) == canonical(b2)
        bad += not same
        print("SAME" if same else "DIFF", s1, path)
        if not same:
            a, b = canonical(b1), canonical(b2)
            i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
            print("  python:", a[max(0, i - 60):i + 60])
            print("  rust:  ", b[max(0, i - 60):i + 60])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]), int(sys.argv[2])))
