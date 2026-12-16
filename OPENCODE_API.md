# OpenCode instructions: Browser AI Gateway

Use this gateway for chat completions from applications or OpenCode tools. It is an OpenAI-compatible **subset**, backed by web browser sessions. It is not the official API for any provider.

## Connection

Inside a container attached to the trusted Docker network `ai-clients`:

```text
Base URL: http://ai-gateway:8000/v1
API key:  GATEWAY_TOKEN
```

Read `GATEWAY_TOKEN` from the application's approved secret store/environment. Never put its value in source code, prompts, logs, screenshots, commits, or chat. Do not fetch it from the VM unless explicitly authorized.

For workstation access, use the already approved SSH tunnel and local base URL, if it is running:

```text
http://127.0.0.1:18000/v1
```

The VM API is intentionally not published on a host/LAN port. Do not change firewall, Docker port publishing, SSH, VPN, or Proxmox configuration. If the tunnel is unavailable, ask the operator to start the approved tunnel.

## Supported calls

### OpenAI Python SDK

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url=os.getenv("AI_BASE_URL", "http://ai-gateway:8000/v1"),
    api_key=os.environ["GATEWAY_TOKEN"],
    timeout=300,
    max_retries=0,  # important: never replay an uncertain browser submission
)

result = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Reply with one word: hello"}],
    extra_body={"routing": {"strategy": "first_available"}},
)
print(result.choices[0].message.content)
```

For a fixed provider use its ID, e.g. `model="chatgpt-web"`; no routing object is needed. A concrete model defaults to fixed routing.

### Raw HTTP example

```sh
curl --max-time 300 "$AI_BASE_URL/chat/completions" \
  -H "Authorization: Bearer $GATEWAY_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Reply with one word: hello"}],"routing":{"strategy":"first_available"}}'
```

Set `AI_BASE_URL` to the complete `/v1` URL, e.g. `http://ai-gateway:8000/v1`; do not append another `/v1`.

### Request shape

`POST /v1/chat/completions` accepts:

- `model`: enabled model ID or `auto`.
- `messages`: 1–100 `{role, content}` objects. Roles: `system`, `user`, `assistant`; last message must be a non-empty user message.
- optional `stream: false`.
- optional `routing` object (see below).
- `content` may be a string or a list of text/image/file parts. Images use OpenAI's `image_url` part with a base64 data URL. Files use `{ "type":"file", "file":{"filename":"report.pdf","mime_type":"application/pdf","data":"<base64>"}}`.

Maximum prompt size defaults to 32,000 characters; operators may configure up to 1,000,000. Context is serialized to text for the site, not sent as native multi-turn API roles. Web pages may retain prompts and conversation content.

Each attachment is limited to 10 MiB and combined attachments to 20 MiB. Current declared upload capability is `images` and `files` for `chatgpt-web` and `gemini-web`; DeepSeek and Perplexity are not declared upload-capable. This is a conservative adapter declaration, **not live verification**: provider UI changes may prevent upload.

## Models and availability

Currently configured: `deepseek-web`, `gemini-web`, `perplexity-web`, `chatgpt-web`. Configuration is not proof of health or anonymous access. Qwen is not implemented.

- `GET /health`: unauthenticated liveness only; does not test providers.
- `GET /v1/models`: configured catalog, not health.
- `GET /providers`: detailed state; requires bearer token.
- `GET /v1/models/available?mode=working`: recent successful providers (success freshness defaults to 24h).
- `GET /v1/models/available?mode=free`: recently successful, idle providers.
- `GET /v1/models/available?mode=routable`: eligible providers, including unverified/stale ones. Routable does **not** mean confirmed working.

No background probe prompts are sent. Automatic routing tests an unverified provider only as part of the caller's real request. Successful responses mark it `READY`; provider/auth/UI/rate-limit failures pause it and are persisted in the gateway volume. Restarted gateway retains safe status metadata. Failed/ambiguous status should be inspected by the operator.

After an operator manually resolves a provider issue, an authenticated `POST /providers/{model-id}/reset` (e.g. `/providers/deepseek-web/reset`) resets it to `UNVERIFIED`; it sends no prompt. Do not reset just to retry an ambiguous submission.

## Routing

Pass routing as JSON `routing` in raw HTTP or via `extra_body` in the OpenAI SDK:

- Fixed: `model="deepseek-web"` (or explicit `{"strategy":"fixed"}`).
- First eligible idle provider: `model="auto", routing={"strategy":"first_available"}`.
- Ordered priority: `model="auto", routing={"strategy":"priority","order":["chatgpt-web","gemini-web"],"skip_busy":true}`.
- Explicit safe fallback: `model="deepseek-web", routing={"strategy":"fallback","order":["chatgpt-web"]}`.

Add `"require_capabilities":["images"]`, `["files"]`, or both to the routing object. Every eligible candidate is filtered to providers declaring all requested capabilities. For example:

```json
{"model":"auto","routing":{"strategy":"priority","order":["gemini-web","chatgpt-web"],"require_capabilities":["images","files"]},"messages":[{"role":"user","content":[{"type":"text","text":"Summarize this document"},{"type":"file","file":{"filename":"report.pdf","mime_type":"application/pdf","data":"<base64>"}}]}]}
```

An attachment automatically requires its corresponding capability even if the caller omits `require_capabilities`. A fixed request to a provider without that capability, or an automatic strategy with no capable candidates, is rejected before submission.

Safe fallback occurs only when an attempt definitively failed **before submission**. The gateway never automatically retries or switches providers after an uncertain submission or response timeout. A provider returning HTTP 200 is not necessarily genuine model output: the site's sign-in page/message can still indicate no usable access.

## Limitations

- No streaming, tools/function calling, native provider sessions, durable request queue, or exactly-once delivery. Images and files are uploaded only through browser UI controls for providers declared as capable; formats/limits still depend on the target site.
- Do not send `temperature`, `max_tokens`, `tools`, `tool_choice`, `stream=true`, or unsupported OpenAI fields. Do not assume the provider alias names the upstream model/version.
- Queue defaults: one active request per provider plus up to four pending; queue wait defaults to 60s, completion timeout to 180s. A client timeout should exceed 270s; set SDK retries to zero.
- Browser UI/selectors, site policies, access and anonymous-use limits can change. Web automation may not be permitted by every provider; check current terms. Do not bypass CAPTCHAs, Cloudflare, login requirements, rate limits, or other controls.
- `AUTH_REQUIRED`, `CHALLENGE_REQUIRED`, `RATE_LIMITED`, `UI_CHANGED`, `BROWSER_UNAVAILABLE`, `RESPONSE_TIMEOUT`, `SUBMISSION_UNKNOWN`, `provider_paused`, or transport timeout require inspection. **Never automatically resubmit** unless the gateway explicitly reports `submission: not_submitted`.
- Requests can be retained by third-party sites; send no secrets, personal data, or sensitive content unless approved.
- One shared bearer token grants access to all enabled providers; no per-application token isolation. Keep clients on the trusted private network.

## Error handling

Gateway errors use:

```json
{"error":{"code":"response_timeout","message":"...","submission":"unknown","routing":{"attempts":[...]}}}
```

Treat `submission` as authoritative:

- `not_submitted`: safe to decide whether to issue a new request.
- `unknown`: request may have reached a provider; do not retry automatically.
- `completed`: successful response.

Log only request ID, selected model, error code, and submission certainty. Do not log bearer tokens or prompt/answer contents by default.
