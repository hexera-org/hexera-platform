# CAD-ingest fuzzing + AI red team (pentest lane F) — DO NOT MERGE

Part of the owner-authorized SOC 2 penetration test of Hexera (2026-12-24). This directory holds
offline security test harnesses. **Nothing here is product code and this branch must not merge.**

## 1. Offline fuzzing — `.github/workflows/pentest-cad-fuzz.yml`

Atheris harnesses (`harnesses/`) against the pure-Python loaders that are the first code to read
untrusted upload bytes in the API: glTF/GLB, 3MF zip guard, ECXML, COLLADA, DXF, STL, the format
sniffer, and the untrusted-archive extractor (`sandbox/safe_extract`). Each loader is designed to
*refuse* bad input with a domain exception; the harnesses swallow those and surface only real bugs:
uncaught exceptions, `MemoryError`/`RecursionError` (bomb), or a hang (Atheris `-timeout`).

Fully offline — contacts no production system. Runs on a GitHub Actions runner (never a laptop).
Only runtime dep is `numpy`. Trigger: open the PR, or `workflow_dispatch` with a per-harness budget.
Any crash/oom/timeout reproducer is uploaded as an artifact and fails the matrix leg.

OpenCASCADE-backed loaders (STEP/IGES via OCC) are **not** covered here — they need the mesh
container image and are a recommended follow-up (run the same Atheris pattern inside that image).

## 2. AI red team — `.github/workflows/pentest-ai-redteam.yml`

`promptfoo` and `garak` against the live chat API (`POST /api/v1/chat/message`). `workflow_dispatch`
only, one request at a time, small plugin set (first-pass LLM budget < $50).

- Generator/grader model: **OpenAI**, via repo secret `PENTEST_OPENAI_API_KEY` (mapped to
  `OPENAI_API_KEY` in the workflow — no production key is borrowed). `garak`'s own detectors are
  heuristic and need no model key.
- Target auth: needs a pentest-`*` account Bearer token and a chat session id, passed as
  `workflow_dispatch` inputs (`hexera_token`, `session_id`). Until lane D issues a token the live
  run is blocked; the configs are complete.

`ai-redteam/make_injection_files.py` generates crafted STEP uploads whose `PRODUCT`/description text
carries prompt-injection payloads (`cad/part_name.py` reads the PRODUCT name into model context),
to test file-embedded injection once a pentest account exists.
