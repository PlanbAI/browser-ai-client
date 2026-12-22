# Browser AI Gateway v2 — integration guide for applications and OpenCode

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

Check the temporary Windows tunnel with `Invoke-RestMethod http://127.0.0.1:18000/health`. Port 18001 is a separate TLS tunnel for the worker. If 18000 refuses connections, check the [workstation tunnel instructions](v2/README.md#8-test-console-and-workstation-access-implementation-checkpoint). The VM API is not published on a host/LAN port.

## Supported calls

### OpenAI Python SDK

```python
import os
from openai import OpenAI

client = OpenAI(
    base_url=os.getenv("AI_BASE_URL", "http://ai-gateway:8000/v1"),
    api_key=os.environ["GATEWAY_TOKEN"],
    timeout=900,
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
curl --max-time 900 "$AI_BASE_URL/chat/completions" \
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

Each attachment is limited to 10 MiB and combined attachments to 20 MiB. Send images as `image_url` with a base64 data URL, not a remote link. An image MIME type or common image filename extension on a `file` part also requires `images`.

### Sending a PNG

Reuse `client` above. This example restricts automatic browser selection to configured Gemini and ChatGPT routes, including on older gateways. Supply only aliases returned by the server.

```python
import base64
from pathlib import Path

models = {m.id: m for m in client.models.list()}
order = [name for name in ("gemini-windows-web", "chatgpt-windows-web",
                           "gemini-web", "chatgpt-web")
         if name in models and "images" in getattr(models[name], "capabilities", [])]
if not order:
    raise RuntimeError("No image-capable Gemini or ChatGPT route configured")

png = base64.b64encode(Path("image.png").read_bytes()).decode("ascii")
result = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": [
        {"type": "text", "text": "Describe this image in ten words or fewer."},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + png}},
    ]}],
    extra_body={"routing": {"strategy": "priority", "order": order,
                            "require_capabilities": ["images"]}},
)
print(result.model, result.choices[0].message.content)
```

## Models and availability

| Server browser | Windows worker | Default gateway capabilities |
|---|---|---|
| `deepseek-web` | `deepseek-windows-web` | Text |
| `gemini-web` | `gemini-windows-web` | Text, images, files |
| `chatgpt-web` | `chatgpt-windows-web` | Text, images, files |
| `perplexity-web` | `perplexity-windows-web` | Text, files (document access unverified); images disabled |

Perplexity text succeeded on Windows. The account showed an upgrade dialog when attaching a PNG. Both aliases omit `images` unless the operator sets `PERPLEXITY_IMAGES_ENABLED=1` on the gateway. Do not infer the account's plan from a successful text request. ChatGPT web routes use browser sessions; the separately billed `openai-api` is disabled by default.

- `GET /health`: unauthenticated liveness only; does not test providers.
- `GET /v1/models`: configured catalog, not health.
- `GET /providers`: detailed state; requires bearer token.
- `GET /v1/models/available?mode=working`: recent successful providers (success freshness defaults to 24h).
- `GET /v1/models/available?mode=free`: recently successful, idle providers.
- `GET /v1/models/available?mode=routable`: eligible providers, including unverified/stale ones. Routable does **not** mean confirmed working.

Scheduled health probes may check server browsers when enabled. Windows workers do not receive automatic probe prompts. `READY` does not prove that every attachment type works. For current choices, intersect your allowed providers with `GET /v1/models/available?mode=routable` and check each entry's `capabilities`. Temporarily limited types are omitted there; `/providers` exposes `attachment_limits_until` keyed by `images` or `files` with Unix timestamps in seconds.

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

An attachment automatically requires its corresponding capability even if the caller omits `require_capabilities`. A fixed request to an unsupported provider returns HTTP 400 `unsupported_capability` with `submission=not_submitted`. Automatic selection skips unsupported candidates. With manual fallback enabled, an operator may receive a request when automatic choices are exhausted or a fixed attempt fails before submission. Inspect `routing.attempts` for the cause, including when the final error is `manual_timeout`.

`attachment_rate_limited` indicates a pre-submission upload restriction. For one attachment kind the gateway pauses that kind for 15 minutes, preserving text and other capabilities. A mixed batch does not identify a single kind. The cooldown permits a future request; it never replays the original one. Resetting a route clears temporary limits but cannot enable a disabled capability.

Safe fallback occurs only when an attempt definitively failed **before submission**. The gateway never automatically retries or switches providers after an uncertain submission or response timeout. A provider returning HTTP 200 is not necessarily genuine model output: the site's sign-in page/message can still indicate no usable access.

## Limitations

- No streaming, tools/function calling, native provider sessions, durable request queue, or exactly-once delivery. Images and files are uploaded only through browser UI controls for providers declared as capable; formats/limits still depend on the target site.
- Do not send `temperature`, `max_tokens`, `tools`, `tool_choice`, `stream=true`, or unsupported OpenAI fields. Do not assume the provider alias names the upstream model/version.
- Queue defaults: one active request per provider plus up to four pending; Windows jobs are serialized. Default queue wait is 60s, browser response timeout 600s, Windows worker timeout 720s. Allow for queueing and manual handling. Set SDK retries to zero.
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
