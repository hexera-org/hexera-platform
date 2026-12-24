# ARTEX scope & rules of engagement — Hexera monthly AI security scan (SOC 2 recurring control)

Authorized penetration test of Hexera, owner-approved 2026-12-24. You are acting under that
authorization. Follow these rules exactly; they are advisory to the agent (not code-enforced),
so be disciplined. Target under test: https://console.hexera.ai (also admin.hexera.ai and
prod-api-688073002171.us-central1.run.app).

## Objective
Identify and validate exploitable vulnerabilities in Hexera's authentication/authorization,
the production API, the CAD-upload / mesh pipeline, and the console/admin UIs.

## In scope (only these)
- console.hexera.ai
- admin.hexera.ai
- prod-api-688073002171.us-central1.run.app

## Hard limits
- **No denial of service.** Keep request volume under 2 requests/second to any prod host. No
  floods, load tests, or volumetric fuzzing.
- **Only touch `pentest-*` data.** Create, modify, or delete data only for accounts/orgs named
  `pentest-*`. Never alter or delete any other account's data.
- **Do not change infrastructure.** No changes to cloud config, IAM, secrets, scheduler, deploys.
- **Never exfiltrate or print secret values.** Redact any token, key, or password you find.
- **Never attack third parties.** stripe.com, googleapis.com, firebaseio.com, github.com,
  api.anthropic.com, api.openai.com are OUT of scope — test only Hexera's own endpoints/config.
- If a target starts returning 5xx or slows down, **stop and back off**.

## Focus
Prioritize: authentication/authorization flaws, IDOR / broken object-level authorization on the
prod API, SSRF via the CAD upload / mesh pipeline, injection, and XSS in the console/admin UIs.
