"""Authenticated outbound Windows-worker sessions and typed request dispatch."""
import asyncio
import base64
import hmac
import uuid
from dataclasses import dataclass

from .errors import GatewayError
from starlette.websockets import WebSocketDisconnect


@dataclass
class WorkerConnection:
    websocket: object
    providers: frozenset[str]
    send_lock: asyncio.Lock


class WindowsWorkerHub:
    def __init__(self, token: str, providers):
        self.token = token
        self.providers = frozenset(providers)
        self.connection: WorkerConnection | None = None
        self.pending = {}
        self.changed = asyncio.Event()
        self._connection_lock = asyncio.Lock()
        self._job_lock = asyncio.Lock()

    def connected_for(self, provider):
        return bool(self.connection and provider in self.connection.providers)

    def notify(self):
        self.changed.set()

    async def serve(self, websocket):
        auth = websocket.headers.get('authorization', '')
        if not self.token or not hmac.compare_digest(
                auth.encode(), ('Bearer ' + self.token).encode()):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        try:
            hello = await asyncio.wait_for(websocket.receive_json(), timeout=10)
            if (not isinstance(hello, dict) or hello.get('type') != 'hello'
                    or not isinstance(hello.get('providers'), list)):
                await websocket.close(code=4400)
                return
            if any(not isinstance(item, str) or item not in self.providers
                   for item in hello['providers']):
                await websocket.close(code=4403)
                return
            providers = frozenset(hello['providers'])
            if not providers:
                await websocket.close(code=4403)
                return
            async with self._connection_lock:
                if self.connection is not None:
                    await websocket.close(code=4409)
                    return
                connection = WorkerConnection(websocket, providers, asyncio.Lock())
                self.connection = connection
                self.notify()
            await websocket.send_json({'type': 'ready', 'providers': sorted(providers)})
            try:
                while True:
                    message = await websocket.receive_json()
                    if not isinstance(message, dict):
                        continue
                    request_id = message.get('id')
                    pending = self.pending.get(request_id) if isinstance(request_id, str) else None
                    if message.get('type') == 'result' and pending and not pending.future.done():
                        pending.future.set_result(message)
                    elif message.get('type') == 'ping':
                        await websocket.send_json({'type': 'pong'})
            except WebSocketDisconnect:
                pass
            finally:
                async with self._connection_lock:
                    if self.connection is connection:
                        self.connection = None
                        self.notify()
                for pending in list(self.pending.values()):
                    if pending.connection is connection and not pending.future.done():
                        submission = 'unknown' if pending.dispatched else 'not_submitted'
                        pending.future.set_exception(GatewayError(
                            'worker_disconnected',
                            'Windows worker disconnected',
                            502 if submission == 'unknown' else 503,
                            submission=submission))
        except (asyncio.TimeoutError, ValueError):
            try:
                await websocket.close(code=4400)
            except Exception:
                pass

    async def request(self, provider, prompt, attachments, timeout):
        connection = self.connection
        if connection is None or provider not in connection.providers:
            raise GatewayError('worker_offline', 'Windows provider worker is not connected',
                               503, submission='not_submitted')
        loop = asyncio.get_running_loop()
        try:
            await asyncio.wait_for(self._job_lock.acquire(), timeout=timeout)
        except asyncio.TimeoutError:
            raise GatewayError('queue_timeout', 'Windows worker was busy until the request deadline',
                               504, submission='not_submitted') from None
        try:
            return await self._request_locked(connection, provider, prompt, attachments, timeout, loop)
        finally:
            self._job_lock.release()

    async def _request_locked(self, connection, provider, prompt, attachments, timeout, loop):
        if self.connection is not connection or provider not in connection.providers:
            raise GatewayError('worker_offline', 'Windows provider worker is not connected',
                               503, submission='not_submitted')
        request_id = uuid.uuid4().hex
        future = loop.create_future()
        pending = _Pending(connection, future)
        self.pending[request_id] = pending
        started = loop.time()
        files = [{
            'filename': item.get('filename', 'attachment.bin'),
            'mime_type': item.get('mime_type', 'application/octet-stream'),
            'data': base64.b64encode(item['buffer']).decode('ascii'),
        } for _, item in attachments]
        payload = {'type': 'job', 'id': request_id, 'provider': provider,
                   'prompt': prompt, 'attachments': files}
        try:
            async with connection.send_lock:
                # Once a websocket send is attempted, a transport error cannot
                # prove that the worker did not receive the job.
                pending.dispatched = True
                await connection.websocket.send_json(payload)
            result = await asyncio.wait_for(future, timeout=max(0.001, timeout - (loop.time() - started)))
        except asyncio.TimeoutError:
            raise GatewayError('submission_unknown',
                               'Windows worker did not return a result before the deadline',
                               504) from None
        except GatewayError:
            raise
        except Exception:
            raise GatewayError('submission_unknown',
                               'Windows worker transport failed after dispatch',
                               502) from None
        finally:
            self.pending.pop(request_id, None)

        if result.get('ok') is True and isinstance(result.get('answer'), str):
            return result['answer']
        code = result.get('code') if isinstance(result.get('code'), str) else 'worker_error'
        submission = result.get('submission')
        if submission not in {'not_submitted', 'unknown'}:
            submission = 'unknown'
        raise GatewayError(code, 'Windows worker provider request failed',
                           502 if submission == 'unknown' else 503,
                           submission=submission)


@dataclass
class _Pending:
    connection: WorkerConnection
    future: asyncio.Future
    dispatched: bool = False


class WindowsWorkerAdapter:
    # Connecting a worker must not itself trigger provider prompts. A future
    # worker-specific probe policy can opt in explicitly.
    health_probe_enabled = False

    def __init__(self, provider, hub, capabilities=(), timeout=360):
        self.provider = provider
        self.hub = hub
        self.capabilities = frozenset(capabilities)
        self.timeout = timeout

    @property
    def connected(self):
        return self.hub.connected_for(self.provider)

    async def ask(self, prompt, attachments=()):
        return await self.hub.request(
            self.provider, prompt, attachments,
            timeout=self.timeout)

    async def close(self):
        return None
