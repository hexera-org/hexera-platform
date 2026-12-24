# Strix scope & rules of engagement: Hexera monthly AI security scan (SOC 2 recurring control)

Authorized penetration test of Hexera, owner-approved 2026-12-24. You are acting under that
authorization. Follow these rules exactly; they are advisory to you (not code-enforced), so be
disciplined.

## In scope
- Production web + API only: `console.hexera.ai`, `admin.hexera.ai`,
  `prod-api-688073002171.us-central1.run.app`.
- In source mode: the Hexera platform repository checked out in the working directory.

## Hard limits
- **No denial of service.** Keep request volume low — under 2 requests/second to any prod host.
  Do not run floods, load tests, or volumetric fuzzing.
- **Only touch `pentest-*` data.** Create, modify, or delete data only for accounts/orgs named
  `pentest-*`. Never alter or delete any other account's data.
- **Do not change infrastructure.** No changes to cloud config, IAM, secrets, scheduler, deploys.
- **Never exfiltrate or print secret values.** Redact any token, key, or password you find.
- **Never attack third parties.** Stripe, Google/Firebase/GCP services, GitHub, and the
  Anthropic/OpenAI APIs are OUT of scope — test only Hexera's own endpoints and configuration.
- If a target starts returning 5xx or slows down, **stop and back off**.

## Authentication
Hexera auth is Firebase / Identity Platform (bearer ID tokens, ~1h expiry). When a `pentest-*`
token is available it is provided in the environment variable `PENTEST_BEARER_TOKEN`; send it as
`Authorization: Bearer <token>`. If no token is set, test only unauthenticated surface.

## Focus
Prioritize: authentication/authorization flaws, IDOR/broken object-level authorization on the
prod API, SSRF via the CAD upload / mesh pipeline, injection, and XSS in the console/admin UIs.
