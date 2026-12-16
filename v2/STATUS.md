# Project status — 2.0.0 (initial MVP)

Date: 2026-12-16. Target: Debian 13 headless, Docker Compose, VM bot-hosting. No server changes performed.

## Implemented
- FastAPI OpenAI-style text completion, models, health, provider statuses, bearer token, body limits.
- Two browser adapters with separate persistent profiles, fresh tabs, bounded in-memory queues, explicit model selection, no silent fallback.
- Xvfb inside Docker, manual noVNC login via SSH tunnel; separate maintenance service and exclusive volume lock.
- No stealth flags; stop on detected login, challenge, limit or uncertain completion. Web providers disabled by default.
- Operator docs, reproducible tests, AGENTS.md update protocol.

## Verified in development environment
- Python 3.13, FastAPI 0.128.2, Playwright 1.57.0, local system Chromium.
- `pytest -q`: 19 passed (14 API/queue tests, 5 offline DOM tests).
- `sh -n entrypoint.sh`: shell syntax checked.
- `python -m compileall -q gateway`: Python compilation checked.
- Offline DOM fixture uses a synthetic URL property because sandbox Chromium denies navigation to fixture.invalid; actual external navigation not tested.
- GitHub repository read successful. Default branch main at 9f8e686872ce9afa84e4925f50ce6dfe85118283. GitHub integration returned 403 Resource not accessible by integration on both create branch and create blob. No GitHub changes made. Package supplied for manual import.

## Not verified / next steps
1. Import into `v2/` on branch `v2.0`; run Docker build on target VM. Review pinned package availability, image dependencies, sandbox configuration, lock and volume ownership.
2. Confirm resource headroom. Connect only permitted provider(s). Test login/noVNC, restart and session persistence; confirm exact account and provider UI.
3. Test actual selector compatibility for DeepSeek and Gemini; use explicit visible completion signals. Check multi-paragraph responses, code, long thinking, error pages, rate limits, redirects and recovery. No provider has been tested live.
4. Check two clients in parallel, API timeout, server reboot, shutdown during request, volume access and failure recovery. Do not retry unknown submissions.
5. Add official API adapters, persisted status/queue metadata, per-client auth, native sessions, streaming, attachments, metrics and admin panel only after MVP validation.
## GitHub import update — 2026-12-16
Branch v2.0 created successfully after permissions were restored. Import targets v2/ only; main is unchanged. Deployment and live tests remain pending.

## Requirements and preflight — 2026-12-16
- Added REQUIREMENTS.md: FR-01 cross-container API (initial implementation, deployment acceptance pending), FR-02 internal Test Console, FR-03 four routing strategies, FR-04 working/free model discovery, FR-05 workstation API access via optional loopback-only SSH tunnel (FR-02–05 pending implementation and acceptance), FR-06 future workstation-hosted Qwen (deferred; transport-neutral extension point only).
- Operator-reported OpenCode preflight: VM 102 has 967 MiB RAM (658 MiB available), 2 vCPU, 16 GiB disk (13 GiB free); SSH OK, Docker 26.1.5, Compose 2.26.1. Previously denied Docker socket access for planb. No deployment, secret creation or live tests performed. Existing dirty legacy checkout untouched.
- Next: check host RAM/storage headroom, obtain explicit resize approval, verify guest filesystem and authorized Docker access, implement FR-02–05 with transport-neutral provider boundary, perform offline and deployment acceptance. Prior 19-test claim refers to development environment, not this VM. Do not implement or connect Qwen-local now.

## Routing checkpoint — 2026-12-16
- Added transport-neutral adapter protocol, explicit submission certainty, routing and availability discovery, configurable freshness and order. Concrete model requests remain fixed; explicit fixed requests can establish initial verification by successful response. Automatic strategies only use recently successful providers. No periodic prompt probes. Disabled/legacy-only providers appear in diagnostics.
- Source changes committed; tests for this checkpoint not yet executed. Next: add routing regression tests, verify safe fallback/deadlines, implement console and workstation access. No VM changes or Qwen connection.


## Console, workstation and routing tests checkpoint — 2026-12-16
- Added self-contained /test console, same-origin authenticated API calls, model/strategy/order controls, working/free status, raw JSON, elapsed time and sanitized curl. Console routes return no-store and CSP. Added optional loopback Compose override; for target Docker 26.1.5 recommend SSH directly to current container private IP without publishing host port, pending actual reachability/isolation check.
- Added deterministic routing/discovery/console source tests. No execution environment or target SSH access used in this checkpoint; test results NOT verified. Earlier 19-pass result is historical and not valid for current HEAD.
- Remaining: run pytest and actual browser console E2E; verify shared deadlines, queue saturation/fairness, explicit validation/recovery and read-only health refresh, provider capability metadata, routing configuration and failure edge cases. Verify Docker dependency availability, build and resource headroom, real cross-container and workstation acceptance. Do not claim FR-01–05 accepted yet. FR-06 remains deferred.
- No VM, Docker privileges, existing local checkout or Qwen changes.


## Routing hardening checkpoint — 2026-12-16
- Reviewed HEAD 134af80. Added explicit no-provider response for empty catalog, unavailable candidate diagnostics, shared absolute execution budget plus queue deadline, and pre-submission certainty for validation/auth errors. Added five regression cases covering empty catalog, all-busy wake-up, fixed queue timeout, strict priority and unavailable preferred fallback.
- Verification: GitHub connector read/write available; attempted local git ls-remote failed with "Could not resolve host: github.com". Cannot obtain exact current checkout in local execution environment via git; new tests not executed. No claim of passing tests or deployment. Next: run exact HEAD in an isolated checkout on workstation (or CI), then address readiness checks and console E2E; keep server preflight gate.
- No VM or Qwen changes.


## Isolated workstation verification — baseline passed — 2026-12-16
- Created a separate worktree checkout of branch `v2.0` at `../browser-ai-client-v2.0`; the dirty legacy `main` checkout was not modified.
- Created an isolated virtual environment `v2/.venv` (Python 3.11.15) and installed `.[test]`: FastAPI 0.128.2, Uvicorn 0.48.0, Playwright 1.57.0, Pydantic 2.13.5, pytest 9.0.2, httpx 0.28.1.
- Command: `.venv/Scripts/python.exe -m pytest -q`. Result: **35 passed** in 20.69s (API, routing, offline DOM/Chromium tests). Only warning: Starlette TestClient `anyio.abc.BlockingPortal` deprecation. No live provider requests were made; no Docker/Proxmox/VM/SSH/VPN changes.
- Next: audit FR-01–FR-05 conformance, add missing edge-case tests and fixes, verify Test Console in a local browser against fake adapters.

## Conformance fixes and local browser console E2E — passed — 2026-12-16
- Fixed issues found during FR-01–FR-05 audit:
  - Multi-message requests with whitespace-only final user content bypassed prompt validation; `gateway/api.py` now rejects them with 400 `invalid_request`, `submission=not_submitted`, before any adapter call.
  - `Router.plan` errors (empty catalog, invalid model/routing) lacked safe routing diagnostics; `gateway/router.py` now attaches routing metadata with `strategy`, `request_id`, empty/attempted list and `selected` without prompts, answers or tokens.
  - Contradictory `model=auto` with `fixed`/`fallback`, non-auto model with automatic strategies, and invalid configured default strategy now return typed 400/config errors consistently.
  - `GET /providers` now includes explicit `status` and `queue_size` aliases (alongside `state`/`queued`) and complete disabled/not-implemented diagnostics; verified evidence and freshness fields retained.
  - Test Console (`gateway/console.py`) now shows per-provider status/queue/last_error summary and routing attempts, and adds `Copy response JSON`; existing plain-text rendering, sanitized curl placeholder, no-storage/no-HTML-injection behavior preserved.
- Added tests:
  - `tests/test_conformance.py` (39 tests): bearer auth on every protected endpoint, whitespace/oversize prompt rejection, safe routing metadata without secrets, read-only discovery without hidden probes, working/free transitions, busy/queued/stale status, invalid routing/config matrix, all four strategies including priority strict vs `skip_busy`, fallback busy wait/`skip_busy`/restricted lists/queue rejection, one attempt per candidate, unknown submission no replay, slot deadline/exception pause, parallel providers with serial per-provider execution, console CSP/no-store/no-CORS/no-storage checks.
  - `tests/test_console_e2e.py` (1 local Chromium E2E against Uvicorn on loopback and deterministic fake adapters): invalid token, valid refresh, unverified->working/free state, routing control states, fixed/priority/fallback sends, copy response JSON and sanitized curl without real token, duplicate click single submission, malicious HTML rendered as plain text, invalid model 404, queue_full 429 through same API/queue, timeout 504 unknown submission without retry, paused provider refresh, empty provider catalog.
- Commands and actual results:
  - `.venv/Scripts/python.exe -m pytest -q` -> **75 passed, 1 warning** in 25.22s (Starlette TestClient anyio deprecation).
  - `.venv/Scripts/python.exe -m pytest -q tests/test_console_e2e.py` -> **1 passed** in 8.61s.
  - `.venv/Scripts/python.exe -m compileall -q gateway` -> exit 0.
  - `sh -n entrypoint.sh` -> exit 0.
  - Local `docker compose` config validation with temporary `.env` copied from `.env.example` and removed afterwards: `compose.yaml` exit 0 (ai-gateway has no published ports; network `clients`), combined `compose.yaml` + `compose.dev-access.yaml` exit 0 (only `127.0.0.1:8000` published). Local Docker 29.8.0; no image build/run and no target VM Docker 26.1.5 changes.
- Changed files: `gateway/api.py`, `gateway/router.py`, `gateway/service.py`, `gateway/console.py`, `tests/test_conformance.py` (new), `tests/test_console_e2e.py` (new), `README.md`, `STATUS.md`.
- Not verified / still pending: real provider sites and prompts, target VM Docker build/run, cross-container FR-01 deployment acceptance, FR-05 SSH/workstation tunnel acceptance, Docker 26.1.5 loopback isolation. No Proxmox, VM 102, Docker privileges, VPN, SSH, existing containers or Qwen changes; FR-06 remains deferred. Next exact step: commit and push this checkpoint to `v2.0`; then obtain operator authorization for target deployment acceptance (build/up in Docker network, independent Compose client over `http://ai-gateway:8000/v1`, private-IP SSH tunnel for /test and workstation API), without live provider smoke tests until separately approved.


## Deployment handoff — 2026-12-16
- Verified via GitHub connector that workstation conformance commit dd5fab7a4ae90f7093ad4647323bcbea96238c8f is the branch head and STATUS.md records 75 passing offline tests (operator/OpenCode report, not rerun here).
- Next: read-only host preflight (`free -h`, `pvesm status`, `qm config 102`, `qm status 102`) and guest preflight (`free -h`, `lsblk -f`, `df -h /`, `id`, `docker ps`, `sudo docker ps` if authorized). Confirm actual RAM/storage headroom, root filesystem layout and Docker permissions. Earlier observed planb Docker socket denial; no evidence yet of a successful permission change.
- Proposed target remains 4 GiB RAM / 32 GiB virtual disk, 2 vCPU; resize and guest filesystem expansion only after explicit approval and layout verification. Do not modify Proxmox network, VPN, SSH, unrelated containers or privileges without approval. Use separate checkout and default unpublished Compose configuration; on Docker 26.1.5 prefer private-container-IP SSH forwarding over loopback port publishing.
- After resource/access gates, build and test deployment with no real provider requests or accounts enabled; perform independent container and workstation acceptance with isolated deterministic fake adapters. Keep live provider validation and Qwen deferred. No server changes made by this documentation checkpoint.


## Deployment authorization / operator checkpoint — 2026-12-16
- Operator reports resources are sufficient and requests proceeding. Current guest RAM, root filesystem capacity and Docker permission changes have not been independently measured here; verify on VM before building. Do not resize or change privileges automatically.
- Next authorized step: deploy isolated v2.0 checkout on bot-hosting using existing authorized Docker access. Keep ENABLED_WEB_PROVIDERS empty, generate secrets only on target, use default unpublished Compose configuration, validate independent ai-clients access, auth, empty catalog and workstation SSH forwarding to the current private container IP. Use isolated fake adapters for completion/routing acceptance; never expose or commit secrets. On failure record exact safe error and stop at blocker. No live provider requests, Qwen connection, or infrastructure changes authorized in this step.
- Deployment itself has not yet been performed. Update STATUS.md with measured resources, exact commit deployed, image/build and test results, tunnel command without secrets, resource use and next steps; commit/push to v2.0.
