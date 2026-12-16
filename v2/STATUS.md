# Project status — 2.0.0 (initial MVP)

Date: 2026-12-16. Target: Debian 13 headless, Docker Compose, VM bot-hosting. Initial MVP snapshot; later deployment and acceptance entries below.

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

## VM deployment and acceptance — 2026-12-16
- Deployed source: branch `v2.0`, commit `1f4108ece9521a97830c83343963c587e7337718`, checkout `/opt/bots/browser-ai-client/v2` on VM 102 (`bot-hosting`). `.env` remains mode 0600, Git-ignored and untouched with `ENABLED_WEB_PROVIDERS` empty; existing `v2_profiles` volume and network `ai-clients` retained. No real AI accounts/providers or Qwen-local connection was made.
- Image `browser-ai-gateway:2.0.0` rebuilt from `1f4108e`: ID `sha256:66cddfe2a9be1120cab2b5128307cb87a7144c6f0ad8b61df05d8a3e56094b42`, size 1,589,934,807 bytes (~1.59 GB). Container `v2-ai-gateway-1` ID `dde0ef5678cc0e59a12ab41ce8790113ec11b84a25dcf6f0ec5fda6faf524ddf`, restart policy `unless-stopped`, healthy, private IP `172.18.0.2` on network `ai-clients`, no host-published ports (`{"8000/tcp":null}`).
- Local source verification: `.venv/Scripts/python.exe -m pytest -q` -> **75 passed, 1 warning** (Starlette/AnyIO deprecation); `python -m compileall -q gateway`, `sh -n entrypoint.sh`, and Compose config validation passed.
- Cross-container acceptance from an ephemeral `python:3.12-slim` container on `ai-clients` (23 checks passed): `ai-gateway` DNS; `/health` 200 `{"status":"ok","version":"2.0.0"}`; missing/invalid bearer token 401 with `WWW-Authenticate: Bearer`; valid token `/v1/models` and `/v1/models/available?mode=working|free` 200 with empty data; `/providers` 200 with safe metadata distinguishing disabled implemented providers from unimplemented ones; `model=auto` on the empty catalog 503 `no_available_provider`, `submission=not_submitted`, empty attempts and safe routing metadata; impossible routing combinations typed 400/404 `invalid_routing`/`model_not_found`; whitespace prompt 400 `invalid_request`; error bodies exclude prompt/token; `/test` 200 with restrictive CSP; no permissive CORS on API.
- Isolated deterministic fake-provider acceptance (`docker run --rm --network none --entrypoint python ...`, 15 checks passed): fixed selects only requested provider with no fallback on pre-submission failure; `first_available` uses both free providers in parallel with serialized per-provider peak 1; busy/free discovery excludes busy slots; priority strict waits while highest priority is busy and `skip_busy` selects a free alternative; fallback uses explicit alternative for unavailable/busy-skip and stops without replay on `submission_unknown`; empty catalog returns `no_available_provider`; queue deadline returns `queue_timeout` with `submission=not_submitted`.
- Workstation access through temporary SSH forwarding `127.0.0.1:18000 -> 172.18.0.2:8000`: local Python client (`AI_BASE_URL=http://127.0.0.1:18000/v1`, bearer token) passed 9 checks (health, empty models/available, safe providers, typed 503 completion, no prompt/token leak, missing/invalid token 401). Playwright Chromium against `http://127.0.0.1:18000/test` passed 25 checks (CSP, no-store/nosniff/no-referrer, invalid token not stored, valid empty-catalog/provider statuses, all strategy control states, no-provider 503 summary/answer/metadata, safe Copy response JSON, sanitized curl placeholder, no storage/token in URL/HTML, no page errors).
- Restart acceptance: `docker compose restart ai-gateway` preserved the container ID/IP/image and `.env` metadata; gateway returned healthy, logs contain only the benign Xvfb `/tmp/.X11-unix` warning and Uvicorn startup/shutdown/startup. Cross-container, local Python API and Playwright console acceptance suites were re-run after restart and all passed. Host `ss -ltnup` shows no host API listener (only local SSH-related listeners and sshd); container `Ports` remains `{"8000/tcp":null}`.
- Final measured resources after restart: container `52.7 MiB` RAM (1.34% of 3.83 GiB limit), `0.38%` CPU, 4 PIDs, net 946 B/0 B, block 0 B/4.1 kB; VM `free -h` 577 MiB used / 3.3 GiB available, swap 12 KiB used / 893 MiB; `df -h /` 15G total, 4.7G used, 9.4G free (34%). Root filesystem was not resized; ~16 GiB remains unpartitioned.
- Neighboring-container API base URL on Docker network `ai-clients`: `http://ai-gateway:8000/v1`. Do not publish container port 8000 to the host/LAN/internet. Workstation tunnel command (tested; local port 18000 maps to container port 8000): `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18000:172.18.0.2:8000 bot-hosting`; open `http://127.0.0.1:18000/test` for the Test Console.
- Not verified / deferred: live provider logins, real-site DOM selectors, live provider completions/timeouts/rate limits, and real Chromium provider-page memory usage (providers intentionally disabled); FR-06 Qwen-local remains deferred. No Proxmox, VPN, SSH, firewall, Docker privilege, other container or secret changes were made. The runtime image was built from `1f4108e`; the accompanying docs-only commit records this acceptance without changing gateway code or the image.

## Token rotation and Test Console show-token checkbox — 2026-12-16
- Source commit `62748a496f4b43954482f44dd36d320100f3034c` (`Add show-token checkbox to Test Console`) adds the `Show token` checkbox (`#showtoken`) to `/test`: the token field remains `type=password` by default and only toggles to `type=text` while the checkbox is checked; it is not persisted, not written to storage/URL, and still masked again after uncheck. Local `pytest -q` passed 75 tests (1 upstream warning). The `.env` file itself is untouched by code commits and was not added to Git.
- `GATEWAY_TOKEN` was rotated on the VM because the previous value was posted in chat history. The new 64-hex token was generated on the VM and written atomically into `/opt/bots/browser-ai-client/v2/.env` while preserving mode `0600`; no value was printed to logs or committed. `.env` `ENABLED_WEB_PROVIDERS` is empty (line value empty); `v2_profiles` volume and `ai-clients` network retained.
- Deployed VM checkout `/opt/bots/browser-ai-client/v2` synced to `62748a4`; image `browser-ai-gateway:2.0.0` rebuilt (ID `sha256:e6b6ec21420d940abaeec38b5547bee7db5db6bff7216477fcd60662906671b3`, 1,588,935,884 bytes). Container `v2-ai-gateway-1` recreated with ID `9872628eee4e1f065ed8b370053172374a3ed91b5a17897f3f69d363d54f39e4`, healthy, IP `172.18.0.2`, no host ports (`{"8000/tcp":null}`), restart `unless-stopped`.
- Post-recreate auth/UI checks: `/health` 200 `ok`; missing token 401; invalid token 401; new token `/v1/models` 200; previous chat-exposed token 401; `/test` 200 contains `id="showtoken" type="checkbox"`; `/test/app.js` contains show-token change handler; new token is not present in HTML. Tunnel on `127.0.0.1:18000 -> 172.18.0.2:8000` remains active and revalidated. Measured after recreate: container `54.31 MiB` RAM (3.83 GiB limit), `0.36%` CPU, 4 PIDs, net 946 B/0 B, block 143 kB/4.1 kB; logs show only benign Xvfb `/tmp/.X11-unix` notice and normal Uvicorn startup.
- For workstation token access without printing it, use the corrected no-pipeline PowerShell variant (read the line into a variable, validate `^[0-9a-f]{64}$`, then `Set-Clipboard -Value $token`). Never publish the value in chat or commit it; if clipboard is unavailable, write to a temporary mode-restricted file, copy manually and delete it.
