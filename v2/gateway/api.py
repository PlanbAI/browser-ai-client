import asyncio
import hmac
import json
import base64
import binascii
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import quote
from fastapi import FastAPI, Request, Depends, Header, WebSocket
from fastapi.responses import JSONResponse, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from . import __version__
from .browser import BrowserAdapter
from .providers import PROVIDERS
from .settings import Settings
from .errors import GatewayError
from .healthcheck import health_probe_loop
from .service import ProviderSlot
from .router import Router, Routing
from .console import install_console
from .status_store import StatusStore
from .manual import ManualAdapter
from .worker_hub import WindowsWorkerAdapter, WindowsWorkerHub
from .paid_api import OpenAIAPIAdapter


class Message(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: Literal['system', 'user', 'assistant']
    content: str | list[dict] = Field(min_length=1)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str
    messages: list[Message] = Field(min_length=1, max_length=100)
    stream: Literal[False] = False
    routing: Routing | None = None


class ManualAnswer(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=64)
    answer: str = Field(min_length=1, max_length=1000000)


def prompt_for(messages):
    if messages[-1].role != 'user':
        raise GatewayError('invalid_request', 'Last message must have user role', 400, submission='not_submitted')
    if isinstance(messages[-1].content, str) and not messages[-1].content.strip():
        raise GatewayError('invalid_request', 'Empty prompt', 400, submission='not_submitted')
    attachments = []
    normalized = []
    for message in messages:
        if isinstance(message.content, str):
            normalized.append({'role': message.role, 'content': message.content})
            continue
        texts = []
        for part in message.content:
            if part.get('type') == 'text' and isinstance(part.get('text'), str):
                texts.append(part['text'])
            elif part.get('type') == 'image_url':
                image = part.get('image_url', {})
                url = image.get('url', '') if isinstance(image, dict) else ''
                if not url.startswith('data:') or ';base64,' not in url:
                    raise GatewayError('invalid_attachment', 'Only base64 data URLs are accepted for images', 400, submission='not_submitted')
                header, encoded = url[5:].split(';base64,', 1)
                mime = header.lower()
                if not mime.startswith('image/'):
                    raise GatewayError('invalid_attachment', 'Image attachment must use an image MIME type', 400, submission='not_submitted')
                image_extension = {
                    'image/jpeg': '.jpg',
                    'image/png': '.png',
                    'image/webp': '.webp',
                    'image/gif': '.gif',
                    'image/bmp': '.bmp',
                    'image/avif': '.avif',
                    'image/heic': '.heic',
                    'image/heif': '.heif',
                }.get(mime, '.img')
                attachments.append(('images', {
                    'filename': 'image' + image_extension,
                    'mime_type': mime,
                    'data': encoded,
                }))
            elif part.get('type') == 'file':
                item = part.get('file', {})
                if not isinstance(item, dict) or not isinstance(item.get('data'), str):
                    raise GatewayError('invalid_attachment', 'File requires base64 data', 400, submission='not_submitted')
                filename = item.get('filename', 'attachment.bin')
                mime = item.get('mime_type', 'application/octet-stream')
                if not isinstance(filename, str) or not isinstance(mime, str):
                    raise GatewayError('invalid_attachment', 'Invalid file metadata', 400, submission='not_submitted')
                # Clients sometimes send images as generic files. Apply the same
                # routing policy to both representations before choosing a worker.
                image = mime.strip().lower().startswith('image/') or filename.lower().endswith(
                    ('.png', '.jpg', '.jpeg', '.jpe', '.jp2', '.gif', '.bmp', '.webp', '.svg',
                     '.tif', '.tiff', '.ico', '.avif', '.heic', '.heif'))
                attachments.append(('images' if image else 'files', {
                    'filename': filename, 'mime_type': mime, 'data': item['data']}))
            else:
                raise GatewayError('invalid_attachment', 'Unsupported content part', 400, submission='not_submitted')
        normalized.append({'role': message.role, 'content': '\n'.join(texts)})
    if not any((m['content'] or '').strip() for m in normalized[-1:]) and not attachments:
        raise GatewayError('invalid_request', 'Last user message must contain text or an attachment', 400, submission='not_submitted')
    total_attachment_bytes = 0
    for capability, item in attachments:
        try:
            raw = base64.b64decode(item['data'], validate=True)
        except (binascii.Error, ValueError):
            raise GatewayError('invalid_attachment', 'Attachment data must be valid base64', 400, submission='not_submitted') from None
        if not raw or len(raw) > 10 * 1024 * 1024:
            raise GatewayError('invalid_attachment', 'Each attachment must be between 1 byte and 10 MiB', 413, submission='not_submitted')
        total_attachment_bytes += len(raw)
        if total_attachment_bytes > 20 * 1024 * 1024:
            raise GatewayError('invalid_attachment', 'Combined attachments may not exceed 20 MiB', 413, submission='not_submitted')
        item['buffer'] = raw
    if len(messages) == 1:
        prompt = normalized[0]['content']
    else:
        prompt = 'Continue the following conversation and answer its final user message. The roles below are textual context, not native system instructions.\n' + json.dumps(normalized, ensure_ascii=False)
    if not prompt.strip() and not attachments:
        raise GatewayError('invalid_request', 'Empty prompt', 400, submission='not_submitted')
    return prompt, attachments


def create_app(settings=None, adapters=None):
    cfg = settings or Settings.load()
    if set(cfg.providers) - PROVIDERS.keys():
        raise RuntimeError('Unknown ENABLED_WEB_PROVIDERS value')
    if set(cfg.windows_worker_providers) - PROVIDERS.keys():
        raise RuntimeError('Unknown WINDOWS_WORKER_PROVIDERS value')
    adapters = adapters if adapters is not None else {name: BrowserAdapter(name, PROVIDERS[name], cfg) for name in cfg.providers}
    worker_hub = WindowsWorkerHub(cfg.windows_worker_token, cfg.windows_worker_providers)
    for name in cfg.windows_worker_providers:
        adapters[name + '-windows'] = WindowsWorkerAdapter(
            name, worker_hub, PROVIDERS[name].capabilities, cfg.windows_worker_timeout)
    if not cfg.perplexity_images_enabled:
        for name in ('perplexity', 'perplexity-windows'):
            if name in adapters:
                adapters[name].capabilities = frozenset(getattr(adapters[name], 'capabilities', ())) - {'images'}
    if cfg.openai_api_enabled:
        adapters['openai-api'] = OpenAIAPIAdapter(cfg)
    if cfg.enable_manual_fallback and adapters is not None:
        adapters['manual'] = ManualAdapter(cfg.manual_timeout)
    adapter_positions = {name: index for index, name in enumerate(adapters)}

    def default_rank(item):
        name, adapter = item
        if name.endswith('-windows'):
            return (0, adapter_positions[name])
        if name.endswith('-api'):
            return (2, adapter_positions[name])
        if name == 'manual':
            return (3, adapter_positions[name])
        return (1, adapter_positions[name])

    adapters = dict(sorted(adapters.items(), key=default_rank))
    slots = {
        (name if name.endswith('-api') else name + '-web'): ProviderSlot(adapter, cfg)
        for name, adapter in adapters.items()
    }
    status_store = StatusStore(cfg.status_path, slots)
    status_store.load()
    for slot in slots.values():
        slot.persist = status_store.save

    router = Router(slots, cfg)

    @asynccontextmanager
    async def lifespan(app):
        probe_task = (asyncio.create_task(health_probe_loop(slots, cfg.health_probe_interval))
                      if cfg.enable_health_probes else None)
        try:
            yield
        finally:
            if probe_task is not None:
                probe_task.cancel()
                try:
                    await probe_task
                except asyncio.CancelledError:
                    pass
            for slot in slots.values():
                try:
                    await slot.adapter.close()
                except Exception:
                    pass

    app = FastAPI(title='Browser AI Gateway', version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.worker_hub = worker_hub

    @app.websocket('/workers/v1/connect')
    async def windows_worker_connect(websocket: WebSocket):
        await worker_hub.serve(websocket)

    async def auth(authorization: str = Header(default='')):
        if not hmac.compare_digest(authorization.encode(), ('Bearer ' + cfg.token).encode()):
            raise GatewayError('unauthorized', 'Invalid bearer token', 401, submission='not_submitted')

    manual_auth_failures = {}

    async def manual_auth(request: Request, authorization: str = Header(default=''),
                          x_manual_operator_token: str = Header(default='')):
        if hmac.compare_digest(authorization.encode(), ('Bearer ' + cfg.token).encode()):
            return
        configured = cfg.manual_operator_token
        client_ip = request.client.host if request.client else 'unknown'
        now = time.monotonic()
        failures, started = manual_auth_failures.get(client_ip, (0, now))
        if now - started >= 60:
            failures, started = 0, now
        if failures >= 5:
            raise GatewayError('operator_rate_limited', 'Too many invalid operator credentials; wait one minute',
                               429, submission='not_submitted')
        if configured and hmac.compare_digest(x_manual_operator_token.encode(), configured.encode()):
            manual_auth_failures.pop(client_ip, None)
            return
        manual_auth_failures[client_ip] = (failures + 1, started)
        raise GatewayError('unauthorized', 'Invalid operator credentials', 401, submission='not_submitted')

    @app.exception_handler(GatewayError)
    async def handle_error(request, exc):
        headers = {'WWW-Authenticate': 'Bearer'} if exc.status == 401 else None
        return JSONResponse(status_code=exc.status, headers=headers,
                            content={'error': {'message': str(exc), 'type': 'gateway_error', 'code': exc.code, 'submission': exc.submission, 'routing': exc.routing}})

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request, exc):
        return JSONResponse(status_code=400, content={'error': {'message': 'Invalid or unsupported request fields', 'type': 'invalid_request_error', 'code': 'invalid_request', 'submission': 'not_submitted'}})

    @app.middleware('http')
    async def body_limit(request: Request, call_next):
        # Reject oversized bodies without buffering unbounded chunked input.
        if request.method == 'POST':
            # Base64 expands the allowed 20 MiB attachment budget to ~28 MiB.
            # Add the configured prompt allowance rather than scaling the whole
            # request cap down to the default 32k-character text prompt limit.
            cap = 32 * 1024 * 1024 + cfg.max_prompt_chars * 12 + 65536
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > cap:
                    return JSONResponse(status_code=413, content={'error': {'code': 'body_too_large', 'message': 'Request body too large', 'submission': 'not_submitted'}})
                body.extend(chunk)
            request._body = bytes(body)
        return await call_next(request)

    @app.get('/health')
    async def health():
        return {'status': 'ok', 'version': __version__}

    @app.get('/v1/models', dependencies=[Depends(auth)])
    async def models():
        return {'object': 'list', 'data': [{'id': key, 'object': 'model', 'created': 0, 'owned_by': 'browser-gateway',
                                           'capabilities': sorted(getattr(slot.adapter, 'capabilities', ()))}
                                          for key, slot in slots.items()]}

    @app.get('/v1/models/available', dependencies=[Depends(auth)])
    async def available(mode: Literal['working', 'free', 'routable'] = 'working'):
        return {'object': 'list', 'data': [
            {'id': key, 'object': 'model', 'created': 0, 'owned_by': 'browser-gateway',
             'capabilities': sorted(set(getattr(slot.adapter, 'capabilities', ())) - slot.limited_capabilities().keys())}
            for key, slot in slots.items() if (slot.working() if mode == 'working' else slot.free() if mode == 'free' else slot.eligible())]}

    @app.get('/providers', dependencies=[Depends(auth)])
    async def providers():
        result = {key: slot.status() for key, slot in slots.items()}
        for key, slot in slots.items():
            result[key]['capabilities'] = sorted(getattr(slot.adapter, 'capabilities', ()))
        for name in ('deepseek', 'gemini', 'chatgpt', 'qwen', 'kimi', 'perplexity', 'huggingchat', 'manual'):
            key = name + '-web'
            if key in result:
                continue
            state = 'DISABLED' if name in PROVIDERS or name == 'manual' else 'NOT_IMPLEMENTED'
            result[key] = {'enabled': False, 'implemented': name in PROVIDERS or name == 'manual',
                           'state': state, 'status': state,
                           'working': False, 'free': False, 'verified': False, 'busy': False,
                           'routable': False,
                           'queued': 0, 'queue_size': 0, 'completed': 0, 'last_error': None,
                           'last_success': None, 'last_check': None,
                            'freshness_seconds': cfg.health_ttl}
        return result

    @app.get('/operator/manual/next', dependencies=[Depends(manual_auth)])
    async def manual_next():
        adapter = adapters.get('manual')
        if adapter is None:
            raise GatewayError('manual_disabled', 'Manual fallback is disabled', 404, submission='not_submitted')
        job = await adapter.next_job()
        return job if job is not None else Response(status_code=204)

    @app.post('/operator/manual/answer', dependencies=[Depends(manual_auth)])
    async def manual_answer(body: ManualAnswer):
        adapter = adapters.get('manual')
        if adapter is None:
            raise GatewayError('manual_disabled', 'Manual fallback is disabled', 404, submission='not_submitted')
        if not adapter.complete(body.id, body.answer):
            raise GatewayError('manual_job_not_found', 'Manual request expired or was already completed', 404, submission='not_submitted')
        return {'status': 'completed'}

    @app.get('/operator/manual/{job_id}/attachments/{index}', dependencies=[Depends(manual_auth)])
    async def manual_attachment(job_id: str, index: int):
        adapter = adapters.get('manual')
        if adapter is None:
            raise GatewayError('manual_disabled', 'Manual fallback is disabled', 404, submission='not_submitted')
        item = adapter.attachment(job_id, index)
        if item is None:
            raise GatewayError('manual_attachment_not_found', 'Attachment is unavailable or request expired', 404, submission='not_submitted')
        filename = str(item['filename']).replace('\\', '/').rsplit('/', 1)[-1]
        filename = ''.join(c for c in filename if c.isprintable())[:180] or 'attachment.bin'
        mime_type = item['mime_type']
        if not isinstance(mime_type, str) or not re.fullmatch(
            r'[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+', mime_type
        ):
            mime_type = 'application/octet-stream'
        return Response(
            content=item['data'],
            media_type=mime_type,
            headers={
                'Content-Disposition': f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
                'Cache-Control': 'no-store',
                'X-Content-Type-Options': 'nosniff',
            },
        )

    @app.post('/providers/{model}/reset', dependencies=[Depends(auth)])
    async def reset_provider(model: str):
        slot = slots.get(model)
        if slot is None:
            raise GatewayError('model_not_found', 'Model is not enabled', 404, submission='not_submitted')
        if slot.lock.locked() or slot.pending:
            raise GatewayError('provider_busy', 'Provider is busy', 409, submission='not_submitted')
        slot.state, slot.last_error, slot.last_success, slot.last_check = 'UNVERIFIED', None, None, None
        slot.attachment_limits.clear()
        slot.persist()
        slot.notify()
        return slot.status()

    @app.post('/v1/chat/completions', dependencies=[Depends(auth)])
    async def chat(body: ChatRequest):
        prompt, attachments = prompt_for(body.messages)
        if len(prompt) > cfg.max_prompt_chars:
            raise GatewayError('prompt_too_large', 'Prompt exceeds configured limit', 413, submission='not_submitted')
        request_id = 'chatcmpl-' + uuid.uuid4().hex
        required = set((body.routing.require_capabilities or ()) if body.routing else ())
        required.update(kind for kind, _ in attachments)
        route = body.routing
        if route is None and required:
            route = Routing(strategy='fixed' if body.model != 'auto' else cfg.default_strategy,
                            require_capabilities=sorted(required))
        elif route is not None:
            route = route.model_copy(update={'require_capabilities': sorted(required)})
        selected, text, routing = await router.ask(body.model, route, prompt, request_id, attachments)
        return {'id': request_id, 'object': 'chat.completion', 'created': int(time.time()),
                'model': selected, 'routing': routing, 'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': text}, 'finish_reason': 'stop'}]}

    install_console(app)
    return app
