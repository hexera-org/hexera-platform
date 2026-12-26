#!/usr/bin/env bash
# The Stripe billing family through the front door, with billing ON, which the recording cannot
# reach (its env has no Stripe key, so it sees only "billing is not configured"). A fake Stripe
# (rust/tools/fake_stripe.py, made-up ids, every request logged) stands in for the provider; both
# servers point their gateway at it through STRIPE_API_BASE. The same request sequence - checkout,
# credit packs, plan change, portal, the admin invoices and the meter sweep, and webhook deliveries
# signed here with a test secret (good, bad, expired, several v1 signatures, duplicates, malformed
# payloads) - goes to the Python API alone and to the Rust front door, each from a fresh database.
# Since main #699 the four customer routes are the organisation owner's from a console session: API keys (the owner's
# own, a member's, one of no organisation), members who are not the owner, a member of two organisations acting in the
# one they are not the owner of, callers of no organisation (409 before the 403) and an owner's address in other case
# and spacing go through each of them, beside the owner's own asks. Since main #703 the credit checkout is any
# member's (still never a key's): the same callers show it open to members and closed to the rest.
# The answers, the rows touched (organisations' billing columns, new ledger entries, the meter
# stamps, stripe_events) and the requests Stripe received (idempotency keys holding a uuid compared
# by shape) must be the same.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
OUT="$(mktemp -d -p ${CHECK_TMP:-${TMPDIR:-/tmp}} stripe.XXXX)"
FAKE_PORT=18990
# the launcher re-reads the env file, so billing goes into a copy of it (made-up values, no real key)
STRIPE_ENV="$LOGS/stripe.env"
{ grep -vE '^(STRIPE_[A-Z_]+|CONSOLE_BASE_URL|EXTRA_CREDITS_AMOUNT)=' "$ENV_FILE"; cat <<EOF
STRIPE_API_KEY=rk_test_check_stripe_example
STRIPE_WEBHOOK_SECRET=whsec_check_stripe_example
STRIPE_API_BASE=http://127.0.0.1:$FAKE_PORT
STRIPE_PRICE_STARTER=price_starter_example
STRIPE_PRICE_STARTER_OVERAGE=price_starter_overage_example
STRIPE_PRICE_TEAM=price_team_example
STRIPE_PRICE_TEAM_OVERAGE=
STRIPE_PRICE_EXTRA_CREDITS=price_extra_example
EXTRA_CREDITS_AMOUNT=500
CONSOLE_BASE_URL=http://console.example.com/
EOF
} > "$STRIPE_ENV"
set -a; . "$STRIPE_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$STRIPE_ENV"
PG=(docker exec -i hexera-record-postgres-1 psql -q -At -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline)
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

prepare() {
  "$ROOT/rust/tools/db_reset.sh"
  "${PG[@]}" <<'SQL'
-- C: a tenant whose checkout the fake refuses; D: a customer whose meter events it refuses; E: no customer yet
INSERT INTO organizations (id, name, slug, created_at, plan, subscription_status, stripe_customer_id) VALUES
  ('0c000000-0000-4000-8000-000000000001', 'Failing Fabrication', 'failing-fabrication', '2026-01-07 09:00:00+00', '', '', NULL),
  ('0d000000-0000-4000-8000-000000000001', 'Meter Mill', 'meter-mill', '2026-01-08 09:00:00+00', 'starter', 'active', 'cus_meter_fail'),
  ('0e000000-0000-4000-8000-000000000001', 'Enterprise Example', 'enterprise-example', '2026-01-09 09:00:00+00', 'enterprise', '', NULL);
INSERT INTO users (id, email, name, created_at) VALUES
  ('0c0c0000-0000-4000-8000-000000000001', 'fail@example.com', 'Fay Fail', '2026-01-07 09:01:00+00');
INSERT INTO memberships (id, user_id, organization_id, role, created_at) VALUES
  ('0c3e0000-0000-4000-8000-000000000001', '0c0c0000-0000-4000-8000-000000000001', '0c000000-0000-4000-8000-000000000001', 'owner', '2026-01-07 09:01:30+00');
-- a member of two organisations: B first (a member there, where its requests act), then C's second owner
INSERT INTO users (id, email, name, created_at) VALUES
  ('0c0c0000-0000-4000-8000-000000000002', 'twofold@example.com', 'Tom Twofold', '2026-01-06 09:30:00+00');
INSERT INTO memberships (id, user_id, organization_id, role, created_at) VALUES
  ('0c3e0000-0000-4000-8000-000000000002', '0c0c0000-0000-4000-8000-000000000002', '0b000000-0000-4000-8000-000000000001', 'member', '2026-01-06 09:31:00+00'),
  ('0c3e0000-0000-4000-8000-000000000003', '0c0c0000-0000-4000-8000-000000000002', '0c000000-0000-4000-8000-000000000001', 'owner', '2026-01-07 09:02:00+00');
-- API keys (made-up secrets, hashed as api_key.hash_secret hashes them): A's owner's, A's member's, and one of no
-- organisation
INSERT INTO api_keys (id, owner_id, organization_id, name, key_prefix, key_hash, plan, created_at) VALUES
  ('0c4e0000-0000-4000-8000-000000000001', 'recorder@example.com', '0a000000-0000-4000-8000-000000000001', 'owner key', 'hx_live_StripeOwner1', '602f8dbf391b22e3758df1442be60f236cfee25d62034d68de8782939628a12a', '', '2026-11-01 09:00:00+00'),
  ('0c4e0000-0000-4000-8000-000000000002', 'recorder-user', '0a000000-0000-4000-8000-000000000001', 'member key', 'hx_live_StripeMembr1', 'ba484f552b07192673efbcaf2c03313700040ba5dd71804c85c8a5f24813f6f0', '', '2026-11-01 09:00:00+00'),
  ('0c4e0000-0000-4000-8000-000000000003', 'nobody@example.com', NULL, 'no organisation', 'hx_live_StripeNoOrg1', 'f5cac577a4995404dfb2c69402818fe3e56f5cf9da36ec01bcb236b30ae68004', '', '2026-11-01 09:00:00+00');
-- unmetered overage: two for A (a customer), one for D (refused by the meter), one for B (no customer), one already metered
INSERT INTO credit_ledger (id, organization_id, entry_type, amount, reason, created_at, metered_at, overage) VALUES
  ('0c1f0000-0000-4000-8000-000000000001', '0a000000-0000-4000-8000-000000000001', 'debit', -40, 'mesh job a1', '2026-12-01 00:00:00+00', NULL, 15),
  ('0c1f0000-0000-4000-8000-000000000002', '0d000000-0000-4000-8000-000000000001', 'debit', -30, 'mesh job d1', '2026-12-01 01:00:00+00', NULL, 30),
  ('0c1f0000-0000-4000-8000-000000000003', '0a000000-0000-4000-8000-000000000001', 'debit', -20, 'mesh job a2', '2026-12-01 02:00:00+00', NULL, 20),
  ('0c1f0000-0000-4000-8000-000000000004', '0b000000-0000-4000-8000-000000000001', 'debit', -10, 'mesh job b1', '2026-12-01 03:00:00+00', NULL, 10),
  ('0c1f0000-0000-4000-8000-000000000005', '0a000000-0000-4000-8000-000000000001', 'debit', -50, 'mesh job a3', '2026-12-01 04:00:00+00', '2026-12-02 00:00:00+00', 50);
SQL
}

run_all() {  # $1 port $2 label
  PORT="$1" WHSEC="$STRIPE_WEBHOOK_SECRET" "$ROOT/.venv/bin/python" -I - > "$OUT/$2.answers" <<'EOF'
import hashlib, hmac, json, os, time, urllib.error, urllib.request
PORT, SECRET = os.environ["PORT"], os.environ["WHSEC"]
A, B, C, D, E = ("0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001",
                 "0c000000-0000-4000-8000-000000000001", "0d000000-0000-4000-8000-000000000001",
                 "0e000000-0000-4000-8000-000000000001")
F = "0f000000-0000-4000-8000-000000000001"  # no such organisation
ADMIN = {"Content-Type": "application/json", "X-Admin-Key": "recording-admin-key-example"}
def user(u): return {"Content-Type": "application/json", "X-User-Id": u}

def ask(label, method, path, headers, body=None):
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method=method, data=data, headers=headers)
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        r = e
    text = r.read().decode()
    keep = {k: r.headers.get(k) for k in ("content-type", "x-frame-options")}
    print(label, r.status, json.dumps(keep, sort_keys=True), text)

def sig(body, t=None, secret=SECRET):
    t = int(time.time()) if t is None else t
    return t, hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()

def hook(label, event, header=None, raw=None):
    body = raw if raw is not None else json.dumps(event).encode()
    if header is None:
        t, s = sig(body)
        header = f"t={t},v1={s}"
    elif callable(header):
        header = header(body)
    ask(label, "POST", "/api/v1/webhooks/stripe", {"Stripe-Signature": header} if header else {}, body)

def ev(eid, kind, obj):
    return {"id": eid, "object": "event", "type": kind, "data": {"object": obj}}

# ---- customer routes
# (recorder-user is a member of A, not its owner: since main #699 refused; each of its asks is made again by A's owner)
ask("checkout-live", "POST", "/api/v1/billing/checkout", user("recorder-user"), {"plan": "starter"})
ask("checkout-live-owner", "POST", "/api/v1/billing/checkout", user("recorder@example.com"), {"plan": "starter"})
ask("checkout-enterprise", "POST", "/api/v1/billing/checkout", user("other@example.com"), {"plan": "Enterprise"})
ask("checkout-quote", "POST", "/api/v1/billing/checkout", user("other@example.com"), {"plan": "it's"})
ask("checkout-first", "POST", "/api/v1/billing/checkout", user("other@example.com"), {"plan": " Team "})
ask("checkout-again", "POST", "/api/v1/billing/checkout", user("other@example.com"), {"plan": "starter"})
ask("checkout-422", "POST", "/api/v1/billing/checkout", user("other@example.com"), {"plan": 5})
ask("credits-3", "POST", "/api/v1/billing/credits/checkout", user("other@example.com"), {"quantity": 3})
ask("credits-default", "POST", "/api/v1/billing/credits/checkout", user("recorder-user"), {})
ask("credits-default-owner", "POST", "/api/v1/billing/credits/checkout", user("recorder@example.com"), {})
ask("credits-422", "POST", "/api/v1/billing/credits/checkout", user("recorder-user"), {"quantity": 0})
ask("portal", "POST", "/api/v1/billing/portal", user("other@example.com"))
ask("portal-no-org", "POST", "/api/v1/billing/portal", user("nobody@example.com"))
ask("plan-held", "POST", "/api/v1/billing/plan", user("recorder-user"), {"plan": "team"})
ask("plan-held-owner", "POST", "/api/v1/billing/plan", user("recorder@example.com"), {"plan": "team"})
ask("plan-change", "POST", "/api/v1/billing/plan", user("recorder-user"), {"plan": "Starter"})
ask("plan-change-owner", "POST", "/api/v1/billing/plan", user("recorder@example.com"), {"plan": "Starter"})
ask("plan-unsubscribed", "POST", "/api/v1/billing/plan", user("other@example.com"), {"plan": "starter"})
ask("plan-unsold", "POST", "/api/v1/billing/plan", user("recorder-user"), {"plan": "enterprise"})
ask("plan-unsold-owner", "POST", "/api/v1/billing/plan", user("recorder@example.com"), {"plan": "enterprise"})
ask("checkout-refused", "POST", "/api/v1/billing/checkout", user("fail@example.com"), {"plan": "starter"})
ask("portal-after-refusal", "POST", "/api/v1/billing/portal", user("fail@example.com"))
# ---- owner only (main #699): keys, members who are not the owner, callers of no organisation, each route
def key(name): return {"Content-Type": "application/json", "Authorization": f"Bearer hx_live_{name}"}
CALLERS = [("key-owner", key("StripeOwner1_stripeOwnerSecretExample")), ("key-member", key("StripeMembr1_stripeMemberSecretExample")),
           ("key-no-org", key("StripeNoOrg1_stripeNoOrgSecretExample")), ("key-wrong", key("StripeOwner1_wrongSecretExample")),
           ("member", user("recorder-user")), ("two-orgs", user("twofold@example.com")), ("no-org", user("nobody@example.com")),
           ("member-upper", user("RECORDER-USER")), ("owner-c", user("fail@example.com"))]
for route, body, bad in (("checkout", {"plan": "starter"}, {"plan": 5}), ("credits/checkout", {"quantity": 2}, {"quantity": 0}),
                         ("plan", {"plan": "team"}, {}), ("portal", None, None)):
    for who, headers in CALLERS:
        ask(f"{who}-{route}", "POST", f"/api/v1/billing/{route}", headers, body)
    if bad is not None:  # (FastAPI's 422 before any of them)
        ask(f"key-owner-422-{route}", "POST", f"/api/v1/billing/{route}", CALLERS[0][1], bad)
        ask(f"member-422-{route}", "POST", f"/api/v1/billing/{route}", user("recorder-user"), bad)
ask("owner-cased-portal", "POST", "/api/v1/billing/portal", user("  Other@Example.COM "))
ask("owner-cased-plan", "POST", "/api/v1/billing/plan", user("OTHER@example.com"), {"plan": "starter"})
ask("two-orgs-owner-elsewhere", "POST", "/api/v1/billing/checkout", user("twofold@example.com"), {"plan": "team"})
ask("member-credits-5", "POST", "/api/v1/billing/credits/checkout", user("recorder-user"), {"quantity": 5})
ask("two-orgs-credits-elsewhere", "POST", "/api/v1/billing/credits/checkout", user(" Twofold@Example.com"), {"quantity": 1})
# ---- admin
ask("invoices", "GET", f"/api/v1/admin/billing/organizations/{A}/invoices", ADMIN)
ask("invoices-limit", "GET", f"/api/v1/admin/billing/organizations/{A}/invoices?limit=1", ADMIN)
ask("invoices-422", "GET", f"/api/v1/admin/billing/organizations/{A}/invoices?limit=abc", ADMIN)
ask("invoices-none", "GET", f"/api/v1/admin/billing/organizations/{E}/invoices", ADMIN)
ask("invoices-wrong-key", "GET", f"/api/v1/admin/billing/organizations/{A}/invoices", {"X-Admin-Key": "wrong"})
ask("raise-new-customer", "POST", f"/api/v1/admin/billing/organizations/{E}/invoices", ADMIN,
    {"amount": 12500, "currency": "EUR", "description": "Annual licence [2027] & support", "days_until_due": 45})
ask("raise-operation", "POST", f"/api/v1/admin/billing/organizations/{E}/invoices", ADMIN,
    {"amount": 300, "description": "Extra seats", "operation_id": "5f0c2a7e-1b2c-4d3e-8f90-a1b2c3d4e5f6"})
ask("raise-control-char", "POST", f"/api/v1/admin/billing/organizations/{A}/invoices", ADMIN,
    {"amount": 7, "description": "bell\u0001"})
ask("raise-latin1", "POST", f"/api/v1/admin/billing/organizations/{A}/invoices", ADMIN,
    {"amount": 8, "description": "Pr\u00fcfung"})
ask("raise-not-latin1", "POST", f"/api/v1/admin/billing/organizations/{A}/invoices", ADMIN,
    {"amount": 9, "description": "\u65e5\u672c"})
ask("raise-line-break", "POST", f"/api/v1/admin/billing/organizations/{A}/invoices", ADMIN,
    {"amount": 10, "description": "two\nlines"})
ask("raise-bad-id", "POST", "/api/v1/admin/billing/organizations/not-an-id/invoices", ADMIN, {"amount": 1, "description": "x"})
ask("raise-unknown", "POST", f"/api/v1/admin/billing/organizations/{F}/invoices", ADMIN, {"amount": 1, "description": "x"})
ask("raise-422", "POST", f"/api/v1/admin/billing/organizations/{A}/invoices", ADMIN, {})
ask("sweep", "POST", "/api/v1/admin/billing/meter/sweep", ADMIN)
ask("sweep-again", "POST", "/api/v1/admin/billing/meter/sweep?limit=5", ADMIN)
ask("sweep-422", "POST", "/api/v1/admin/billing/meter/sweep?limit=x", ADMIN)
# ---- webhooks
sub_b = {"id": "sub_check_b", "object": "subscription", "status": "active", "current_period_end": 1798761600,
         "metadata": {"organization_id": B, "plan": "starter"},
         "items": {"object": "list", "data": [
             {"price": {"id": "price_overage_x", "recurring": {"usage_type": "metered"}}},
             {"price": {"id": "price_team_example", "object": "price", "unit_amount_decimal": "2900",
                        "recurring": {"usage_type": "licensed"}}}]}}
hook("hook-no-signature", ev("evt_1", "customer.subscription.updated", sub_b), header="")
hook("hook-bad-signature", ev("evt_1", "customer.subscription.updated", sub_b), header=lambda b: f"t={int(time.time())},v1=deadbeef")
hook("hook-expired", ev("evt_1", "customer.subscription.updated", sub_b), header=lambda b: "t=%d,v1=%s" % sig(b, int(time.time()) - 400))
hook("hook-v0-only", ev("evt_1", "customer.subscription.updated", sub_b), header=lambda b: "t=%d,v0=%s" % sig(b))
hook("hook-wrong-secret", ev("evt_1", "customer.subscription.updated", sub_b),
     header=lambda b: "t=%d,v1=%s" % sig(b, secret="whsec_other_example"))
hook("hook-subscription", ev("evt_1", "customer.subscription.updated", sub_b),
     header=lambda b: "t={0},v1=00ff,v1={1}".format(*sig(b)))
hook("hook-duplicate", ev("evt_1", "customer.subscription.updated", sub_b))
hook("hook-invoice-cycle", ev("evt_2", "invoice.paid", {"id": "in_x", "billing_reason": "subscription_cycle",
                                                         "customer": "cus_recording_example"}))
hook("hook-invoice-manual", ev("evt_3", "invoice.paid", {"id": "in_y", "billing_reason": "manual", "customer": "cus_recording_example"}))
hook("hook-credit-pack", ev("evt_4", "checkout.session.completed", {
    "id": "cs_1", "payment_status": "paid", "customer": {"id": "cus_recording_example", "object": "customer"},
    "metadata": {"organization_id": A, "credit_pack": "one_off", "total_credits": " 1_500 "}}))
hook("hook-unpaid", ev("evt_5", "checkout.session.completed", {"id": "cs_2", "payment_status": "unpaid",
                                                                "metadata": {"organization_id": A}}))
hook("hook-deleted", ev("evt_6", "customer.subscription.deleted", {"id": "sub_check_b", "metadata": {"organization_id": B}}))
hook("hook-invoice-snapshot", ev("evt_7", "invoice.paid", {
    "id": "in_z", "billing_reason": "subscription_create", "customer": {"id": "cus_fake_0b000000"},
    "parent": {"subscription_details": {"metadata": {"plan": "Starter"}}}}))
hook("hook-unhandled", ev("evt_8", "charge.succeeded", {"id": "ch_1"}))
hook("hook-bad-metadata", ev("evt_9", "customer.subscription.updated", {"id": "sub_q", "metadata": "oops"}))
hook("hook-unknown-org", ev("evt_10", "checkout.session.completed", {
    "id": "cs_3", "payment_status": "paid", "metadata": {"organization_id": F, "credit_pack": "one_off", "total_credits": "5"}}))
hook("hook-bad-json", None, raw=b'{"id": "evt_11", ')
hook("hook-no-id", {"object": "event", "type": "invoice.paid", "data": {"object": {}}})
hook("hook-v2", {"id": "evt_12", "object": "v2.core.event", "type": "invoice.paid", "data": {"object": {}}})
hook("hook-too-large", None, raw=b'{"id": "evt_13", "pad": "' + b"x" * (256 * 1024) + b'"}')
hook("hook-underscore-stamp", ev("evt_14", "invoice.payment_failed", {"customer": "cus_recording_example"}),
     header=lambda b: (lambda t, s: f"t={str(t)[:4]}_{str(t)[4:]},v1={s}")(*sig(b)))
hook("hook-non-ascii-header", ev("evt_15", "invoice.paid", {"billing_reason": "manual"}),
     header=lambda b: "t={0},v1={1},v1=\u00e4".format(*sig(b)))
hook("hook-long-int", None, raw=('{"id": "evt_16", "object": "event", "type": "customer.subscription.created", '
                                 '"data": {"object": {"id": "sub_long", "status": "trialing", "quantity": 123456789012345678901234, '
                                 '"metadata": {"organization_id": "%s"}}}}' % B).encode())
hook("hook-bad-period", ev("evt_17", "customer.subscription.updated", {"id": "sub_p", "metadata": {"organization_id": B},
                                                                         "current_period_end": "abc"}))
hook("hook-string-period", ev("evt_18", "customer.subscription.created", {
    "id": "sub_s", "status": " past_due ", "current_period_end": "1798761600", "metadata": {"organization_id": B, "plan": "STARTER"}}))
hook("hook-list-object", {"id": "evt_19", "object": "event", "type": "invoice.paid", "data": {"object": [["billing_reason", "x"]]}})
hook("hook-null-id", {"id": None, "object": "event", "type": "invoice.payment_failed", "data": {"object": {}}})
EOF
  "${PG[@]}" -c "SELECT id, plan, subscription_status, current_period_end, stripe_customer_id, stripe_subscription_id
                   FROM organizations ORDER BY id" > "$OUT/$2.organizations"
  "${PG[@]}" -c "SELECT organization_id, entry_type, amount, reason, overage,
                        CASE WHEN created_at > now() - interval '1 hour' THEN 'new' ELSE 'seeded' END,
                        CASE WHEN metered_at IS NULL THEN 'unmetered' WHEN metered_at > now() - interval '1 hour' THEN 'metered now' ELSE 'metered before' END
                   FROM credit_ledger WHERE created_at > now() - interval '1 hour' OR overage > 0
                   ORDER BY organization_id, reason, amount" > "$OUT/$2.ledger"
  "${PG[@]}" -c "SELECT id, event_type FROM stripe_events ORDER BY id" > "$OUT/$2.events"
  sed -E 's/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/[uuid]/g' "$OUT/$2.stripe.raw" > "$OUT/$2.stripe"
}

FAKE=""
cleanup() { kill $FAKE ${PY:-} ${RS:-} 2>/dev/null || true; }
trap cleanup EXIT
start_fake() {  # $1 label
  : > "$OUT/$1.stripe.raw"
  python3 -I "$ROOT/rust/tools/fake_stripe.py" "$FAKE_PORT" "$OUT/$1.stripe.raw" & FAKE=$!
  for _ in $(seq 1 20); do curl -s "http://127.0.0.1:$FAKE_PORT/" >/dev/null && break; sleep 0.2; done
  : > "$OUT/$1.stripe.raw"
}

prepare; start_fake python
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/stripe-python.log" 2>&1 & PY=$!
wait_ready 18100; run_all 18100 python; kill "$PY"; wait "$PY" 2>/dev/null || true; kill "$FAKE"; wait "$FAKE" 2>/dev/null || true

prepare; start_fake rust
RUST_ANYTHING_FALLBACK_LOG="$OUT/rust.fallbacks" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/stripe-rust.log" 2>&1 & RS=$!
wait_ready 18200; run_all 18200 rust; kill "$RS"; wait "$RS" 2>/dev/null || true; kill "$FAKE"; wait "$FAKE" 2>/dev/null || true

bad=0
for k in answers organizations ledger events stripe; do
  if cmp -s "$OUT/python.$k" "$OUT/rust.$k"; then echo "SAME $k ($(wc -l < "$OUT/rust.$k") lines)"; else echo "DIFF $k"; diff "$OUT/python.$k" "$OUT/rust.$k" | head -20; bad=1; fi
done
# what the front door handed to Python: only the inputs it leaves there (an invoice
# key with a control character, and the webhook deliveries whose reading it does not model: a header
# with non-ASCII text, a body serde_json cannot parse (Python's json reads NaN, huge exponents, lone
# surrogates), an integer past 64 bits, a payload object that is not a mapping); the rest is Rust's
A=0a000000-0000-4000-8000-000000000001
sort > "$OUT/expected.fallbacks" <<EOF
POST /api/v1/admin/billing/organizations/$A/invoices
POST /api/v1/webhooks/stripe
POST /api/v1/webhooks/stripe
POST /api/v1/webhooks/stripe
POST /api/v1/webhooks/stripe
EOF
sort "$OUT/rust.fallbacks" > "$OUT/rust.fallbacks.sorted" 2>/dev/null || : > "$OUT/rust.fallbacks.sorted"
if cmp -s "$OUT/expected.fallbacks" "$OUT/rust.fallbacks.sorted"; then
  echo "SAME fallbacks ($(wc -l < "$OUT/rust.fallbacks.sorted") requests left to Python, as expected)"
else
  echo "DIFF fallbacks"; diff "$OUT/expected.fallbacks" "$OUT/rust.fallbacks.sorted" | head -20; bad=1
fi
echo "evidence: $OUT"
exit $bad
