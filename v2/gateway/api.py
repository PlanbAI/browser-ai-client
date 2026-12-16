import hmac
import json
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal
from fastapi import FastAPI, Request, Depends, Header
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from . import __version__
from .browser import BrowserAdapter
from .providers import PROVIDERS
from .settings import Settings
from .errors import GatewayError
from .service import ProviderSlot
from .router import Router, Routing
from .console import install_console
from .status_store import StatusStore


class Message(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: Literal['system', 'user', 'assistant']
    content: str = Field(min_length=1, max_length=1000000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str
    messages: list[Message] = Field(min_length=1, max_length=100)
    stream: Literal[False] = False
    routing: Routing | None = None


def prompt_for(messages):
    if messages[-1].role != 'user':
        raise GatewayError('invalid_request', 'Last message must have user role', 400, submission='not_submitted')
    if not messages[-1].content.strip():
        raise GatewayError('invalid_request', 'Empty prompt', 400, submission='not_submitted')
    if len(messages) == 1:
        prompt = messages[0].content
    else:
        prompt = 'Continue the following conversation and answer its final user message. The roles below are textual context, not native system instructions.\n' + json.dumps([m.model_dump() for m in messages], ensure_ascii=False)
    if not prompt.strip():
        raise GatewayError('invalid_request', 'Empty prompt', 400, submission='not_submitted')
    return prompt


def create_app(settings=None, adapters=None):
    cfg = settings or Settings.load()
    if set(cfg.providers) - PROVIDERS.keys():
        raise RuntimeError('Unknown ENABLED_WEB_PROVIDERS value')
    adapters = adapters if adapters is not None else {name: BrowserAdapter(name, PROVIDERS[name], cfg) for name in cfg.providers}
    slots = {name + '-web': ProviderSlot(adapter, cfg) for name, adapter in adapters.items()}
    status_store = StatusStore(cfg.status_path, slots)
    status_store.load()
    for slot in slots.values():
        slot.persist = status_store.save

    router = Router(slots, cfg)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            for slot in slots.values():
                try:
                    await slot.adapter.close()
                except Exception:
                    pass

    app = FastAPI(title='Browser AI Gateway', version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    async def auth(authorization: str = Header(default='')):
        if not hmac.compare_digest(authorization.encode(), ('Bearer ' + cfg.token).encode()):
            raise GatewayError('unauthorized', 'Invalid bearer token', 401, submission='not_submitted')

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
            cap = cfg.max_prompt_chars * 12 + 65536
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
        return {'object': 'list', 'data': [{'id': key, 'object': 'model', 'created': 0, 'owned_by': 'browser-gateway'} for key in slots]}

    @app.get('/v1/models/available', dependencies=[Depends(auth)])
    async def available(mode: Literal['working', 'free', 'routable'] = 'working'):
        return {'object': 'list', 'data': [
            {'id': key, 'object': 'model', 'created': 0, 'owned_by': 'browser-gateway'}
            for key, slot in slots.items() if (slot.working() if mode == 'working' else slot.free() if mode == 'free' else slot.eligible())]}

    @app.get('/providers', dependencies=[Depends(auth)])
    async def providers():
        result = {key: slot.status() for key, slot in slots.items()}
        for name in ('deepseek', 'gemini', 'chatgpt', 'qwen', 'kimi', 'perplexity', 'huggingchat'):
            key = name + '-web'
            if key in result:
                continue
            state = 'DISABLED' if name in PROVIDERS else 'NOT_IMPLEMENTED'
            result[key] = {'enabled': False, 'implemented': name in PROVIDERS,
                           'state': state, 'status': state,
                           'working': False, 'free': False, 'verified': False, 'busy': False,
                           'routable': False,
                           'queued': 0, 'queue_size': 0, 'completed': 0, 'last_error': None,
                           'last_success': None, 'last_check': None,
                           'freshness_seconds': cfg.health_ttl}
        return result

    @app.post('/providers/{model}/reset', dependencies=[Depends(auth)])
    async def reset_provider(model: str):
        slot = slots.get(model)
        if slot is None:
            raise GatewayError('model_not_found', 'Model is not enabled', 404, submission='not_submitted')
        if slot.lock.locked() or slot.pending:
            raise GatewayError('provider_busy', 'Provider is busy', 409, submission='not_submitted')
        slot.state, slot.last_error, slot.last_success, slot.last_check = 'UNVERIFIED', None, None, None
        slot.persist()
        slot.notify()
        return slot.status()

    @app.post('/v1/chat/completions', dependencies=[Depends(auth)])
    async def chat(body: ChatRequest):
        prompt = prompt_for(body.messages)
        if len(prompt) > cfg.max_prompt_chars:
            raise GatewayError('prompt_too_large', 'Prompt exceeds configured limit', 413, submission='not_submitted')
        request_id = 'chatcmpl-' + uuid.uuid4().hex
        selected, text, routing = await router.ask(body.model, body.routing, prompt, request_id)
        return {'id': request_id, 'object': 'chat.completion', 'created': int(time.time()),
                'model': selected, 'routing': routing, 'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': text}, 'finish_reason': 'stop'}]}

    install_console(app)
    return app
