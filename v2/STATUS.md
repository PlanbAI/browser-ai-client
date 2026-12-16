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
