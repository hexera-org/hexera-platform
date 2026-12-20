#!/usr/bin/env python3
"""A fake of the slice of Stripe's REST API the billing gateway calls, for rust/tools/check_stripe.sh.

Usage: fake_stripe.py PORT LOG. Every request is appended to LOG as one JSON line: method, path (with
its query), the raw form body, the Idempotency-Key and Stripe-Version headers, and only the SCHEME of
the Authorization header (never the key). Answers are canned and deterministic (made-up ids), so the
Python API and the Rust front door see the same provider. Two made-up failure hooks: a checkout
session for the organisation 0c000000-0000-4000-8000-000000000001 is refused (402), and a meter event
for the customer cus_meter_fail is refused (400), which is how the callers' error paths are reached.
Standard library only.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

FAILING_ORG = "0c000000-0000-4000-8000-000000000001"
FAILING_METER_CUSTOMER = "cus_meter_fail"
CREATED = 1767225600  # 2026-01-01T00:00:00Z


def invoice(n, customer, amount, currency, status):
    return {"id": f"in_fake_{n}", "object": "invoice", "number": f"FAKE-{n:04d}", "status": status,
            "customer": customer, "amount_due": amount, "amount_paid": 0, "currency": currency,
            "created": CREATED + n, "hosted_invoice_url": f"https://invoice.example.com/i/in_fake_{n}"}


class Fake(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    log_path = ""

    def log_message(self, *args):  # quiet: the request log is the JSON file
        pass

    def _answer(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Request-Id", "req_fake")
        self.end_headers()
        self.wfile.write(data)

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        auth = self.headers.get("Authorization", "")
        entry = {"method": self.command, "path": self.path, "body": raw,
                 "idempotency_key": self.headers.get("Idempotency-Key"),
                 "stripe_version": self.headers.get("Stripe-Version"),
                 "authorization": auth.split(" ", 1)[0] if auth else None,
                 "content_type": self.headers.get("Content-Type")}
        with open(self.log_path, "a", encoding="utf-8") as log:
            log.write(json.dumps(entry, sort_keys=True) + "\n")
        form = dict(parse_qsl(raw, keep_blank_values=True))
        url = urlsplit(self.path)
        path, query = url.path, dict(parse_qsl(url.query, keep_blank_values=True))
        if self.command == "POST" and path == "/v1/customers":
            org = form.get("metadata[organization_id]", "")
            return self._answer(200, {"id": f"cus_fake_{org[:8]}", "object": "customer",
                                      "email": form.get("email"), "name": form.get("name")})
        if self.command == "POST" and path == "/v1/checkout/sessions":
            if form.get("metadata[organization_id]") == FAILING_ORG:
                return self._answer(402, {"error": {"type": "card_error", "message": "made-up refusal"}})
            return self._answer(200, {"id": "cs_fake_1", "object": "checkout.session", "mode": form.get("mode"),
                                      "url": f"https://checkout.example.com/c/pay/cs_fake_{form.get('mode')}"})
        if self.command == "POST" and path == "/v1/billing_portal/sessions":
            kind = form.get("flow_data[type]", "home")
            return self._answer(200, {"id": "bps_fake_1", "object": "billing_portal.session",
                                      "url": f"https://billing.example.com/p/session/{kind}"})
        if self.command == "POST" and path == "/v1/billing/meter_events":
            if form.get("payload[stripe_customer_id]") == FAILING_METER_CUSTOMER:
                return self._answer(400, {"error": {"type": "invalid_request_error", "message": "made-up refusal"}})
            return self._answer(200, {"object": "billing.meter_event", "event_name": form.get("event_name")})
        if self.command == "POST" and path == "/v1/invoiceitems":
            return self._answer(200, {"id": "ii_fake_1", "object": "invoiceitem"})
        if self.command == "POST" and path == "/v1/invoices":
            return self._answer(200, {"id": "in_fake_7", "object": "invoice", "status": "draft"})
        if self.command == "POST" and path.startswith("/v1/invoices/") and path.endswith("/finalize"):
            return self._answer(200, invoice(7, "cus", 12500, "eur", "open"))
        if self.command == "GET" and path == "/v1/invoices":
            customer = query.get("customer", "")
            rows = [invoice(1, customer, 4900, "usd", "paid"),
                    {"id": "in_fake_2", "object": "invoice", "number": None, "status": "draft",
                     "amount_due": "300", "amount_paid": None, "currency": "usd", "created": None,
                     "hosted_invoice_url": None}]
            return self._answer(200, {"object": "list", "data": rows[: int(query.get("limit", "10"))],
                                      "has_more": False, "url": "/v1/invoices"})
        return self._answer(404, {"error": {"type": "invalid_request_error", "message": "no such route"}})

    do_GET = do_POST = do_DELETE = _handle


def main():
    port, log_path = int(sys.argv[1]), sys.argv[2]
    Fake.log_path = log_path
    ThreadingHTTPServer(("127.0.0.1", port), Fake).serve_forever()


if __name__ == "__main__":
    main()
