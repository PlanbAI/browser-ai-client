"""Windows workstation browser worker; connects outbound to the central gateway."""
import asyncio
import base64
import json
import logging
import os
import ssl
from contextlib import suppress
from pathlib import Path

import websockets
from websockets.exceptions import ConnectionClosed

from .browser import BrowserAdapter, SharedChromeSession
from .errors import GatewayError
from .providers import PROVIDERS
from .settings import Settings

log = logging.getLogger('gateway.workstation_worker')


def _worker_config():
    uri = os.getenv('WORKER_GATEWAY_WS_URL', '')
    token = os.getenv('WINDOWS_WORKER_TOKEN', '')
    providers = tuple(dict.fromkeys(
        name.strip() for name in os.getenv('WINDOWS_WORKER_PROVIDERS', '').split(',')
        if name.strip()))
    ca_file = Path(os.getenv('WORKER_CA_FILE', ''))
    connection_mode = os.getenv('WORKER_CHROME_CONNECTION', 'persistent').strip().lower()
    local_app_data = os.getenv('LOCALAPPDATA', '')
    default_data_dir = Path(local_app_data) / 'Google' / 'Chrome' / 'User Data' if local_app_data else None
    data_dir = Path(os.getenv('CHROME_USER_DATA_DIR', str(default_data_dir or '')))
    profile_directory = os.getenv('CHROME_PROFILE_DIRECTORY', 'Default')
    if not uri.startswith('wss://'):
        raise RuntimeError('WORKER_GATEWAY_WS_URL must use wss://')
    if len(token) < 32:
        raise RuntimeError('WINDOWS_WORKER_TOKEN must be at least 32 characters')
    if not providers or set(providers) - PROVIDERS.keys():
        raise RuntimeError('WINDOWS_WORKER_PROVIDERS must list supported providers')
    if not ca_file.is_file():
        raise RuntimeError('WORKER_CA_FILE must point to the gateway TLS certificate')
    if not data_dir.is_dir():
        raise RuntimeError('CHROME_USER_DATA_DIR does not exist')
    if not profile_directory or any(c in profile_directory for c in '\\/:'):
        raise RuntimeError('Invalid CHROME_PROFILE_DIRECTORY')
    if connection_mode not in {'persistent', 'extension'}:
        raise RuntimeError('WORKER_CHROME_CONNECTION must be persistent or extension')
    return uri, token, providers, ca_file, data_dir, profile_directory, connection_mode


async def _handle_job(websocket, message, adapters):
    request_id = message.get('id')
    provider = message.get('provider')
    prompt = message.get('prompt')
    if (not isinstance(request_id, str) or len(request_id) > 64
            or provider not in adapters or not isinstance(prompt, str)):
        if isinstance(request_id, str):
            await websocket.send(json.dumps({
                'type': 'result', 'id': request_id, 'ok': False,
                'code': 'invalid_worker_job', 'submission': 'not_submitted'}))
        return
    attachments = []
    try:
        raw_attachments = message.get('attachments', [])
        if not isinstance(raw_attachments, list) or len(raw_attachments) > 20:
            raise ValueError
        total_size = 0
        for item in raw_attachments:
            if not isinstance(item, dict) or not isinstance(item.get('data'), str):
                raise ValueError
            data = base64.b64decode(item['data'], validate=True)
            total_size += len(data)
            if not data or len(data) > 10 * 1024 * 1024 or total_size > 20 * 1024 * 1024:
                raise ValueError
            filename = item.get('filename', 'attachment.bin')
            mime_type = item.get('mime_type', 'application/octet-stream')
            if not isinstance(filename, str) or len(filename) > 255 or not isinstance(mime_type, str):
                raise ValueError
            capability = 'images' if mime_type.startswith('image/') else 'files'
            attachments.append((capability, {
                'filename': Path(filename).name or 'attachment.bin',
                'mime_type': mime_type,
                'buffer': data,
            }))
    except (ValueError, TypeError):
        await websocket.send(json.dumps({
            'type': 'result', 'id': request_id, 'ok': False,
            'code': 'invalid_attachment', 'submission': 'not_submitted'}))
        return

    await websocket.send(json.dumps({'type': 'accepted', 'id': request_id}))
    try:
        answer = await adapters[provider].ask(prompt, attachments=attachments)
        await websocket.send(json.dumps({
            'type': 'result', 'id': request_id, 'ok': True,
            'answer': answer, 'submission': 'completed'}))
    except GatewayError as exc:
        log.warning(
            'Worker provider job failed before completion: provider=%s code=%s '
            'submission=%s detail=%s',
            provider, exc.code, exc.submission, str(exc)[:500],
        )
        await websocket.send(json.dumps({
            'type': 'result', 'id': request_id, 'ok': False,
            'code': exc.code, 'submission': exc.submission}))
    except ConnectionClosed:
        raise
    except Exception:
        log.exception('Worker job failed unexpectedly; request outcome is unknown')
        await websocket.send(json.dumps({
            'type': 'result', 'id': request_id, 'ok': False,
            'code': 'worker_error', 'submission': 'unknown'}))


async def maintain_tabs(shared, sites, lock):
    delay = 5
    while True:
        try:
            async with lock:
                await shared.restore_tabs(sites)
            delay = 15
        except Exception as exc:
            log.warning('Browser recovery failed (%s); retrying', type(exc).__name__)
            delay = min(delay * 2, 60)
        await asyncio.sleep(delay)


async def run_worker():
    # Chrome's extension relay can fail to reach an IPv6-only localhost
    # listener on Windows. Prefer IPv4 for Playwright's Node driver so the
    # extension receives a ws://127.0.0.1 endpoint.
    os.environ.setdefault('NODE_OPTIONS', '--dns-result-order=ipv4first')
    uri, token, providers, ca_file, data_dir, profile_directory, connection_mode = _worker_config()
    tls = ssl.create_default_context(cafile=str(ca_file))
    config = Settings(
        token='x' * 32,
        profile_root=data_dir,
        browser_channel='chrome',
        response_timeout=float(os.getenv('RESPONSE_TIMEOUT', '600')),
        queue_timeout=float(os.getenv('QUEUE_TIMEOUT', '60')),
        max_pending=1,
        sandbox=os.getenv('CHROMIUM_SANDBOX', '0') == '1',
    )
    shared = SharedChromeSession(
        data_dir, profile_directory, config.sandbox, connection_mode=connection_mode)
    adapters = {
        name: BrowserAdapter(name, PROVIDERS[name], config, shared_session=shared)
        for name in providers
    }
    browser_lock = asyncio.Lock()
    recovery = None
    if connection_mode == 'extension' and os.getenv('WORKER_RESTORE_TABS') == '1':
        if not os.getenv('PLAYWRIGHT_MCP_EXTENSION_TOKEN', '').strip():
            raise RuntimeError('Automatic tab recovery requires an extension token')
        sites = {name: PROVIDERS[name] for name in providers}
        recovery = asyncio.create_task(maintain_tabs(shared, sites, browser_lock))
    delay = 1
    try:
        while True:
            try:
                async with websockets.connect(
                    uri,
                    additional_headers={'Authorization': 'Bearer ' + token},
                    ssl=tls,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=36 * 1024 * 1024,
                    close_timeout=5,
                ) as websocket:
                    await websocket.send(json.dumps({
                        'type': 'hello',
                        'providers': list(providers),
                        'worker_id': os.getenv('COMPUTERNAME', 'windows-workstation'),
                    }))
                    ready = json.loads(await asyncio.wait_for(websocket.recv(), timeout=10))
                    if not isinstance(ready, dict) or ready.get('type') != 'ready':
                        raise RuntimeError('Gateway did not accept worker registration')
                    log.info('Connected to central gateway for %s', ','.join(providers))
                    delay = 1
                    async for message in websocket:
                        try:
                            message = json.loads(message)
                        except (TypeError, ValueError):
                            continue
                        if isinstance(message, dict) and message.get('type') == 'job':
                            async with browser_lock:
                                await _handle_job(websocket, message, adapters)
                        elif isinstance(message, dict) and message.get('type') == 'pong':
                            continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Gateway worker connection failed (%s); reconnecting', type(exc).__name__)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
    finally:
        if recovery:
            recovery.cancel()
            with suppress(asyncio.CancelledError):
                await recovery
        await shared.close()


def main():
    logging.basicConfig(level=os.getenv('LOG_LEVEL', 'INFO'))
    if os.name != 'nt':
        return asyncio.run(run_worker())
    # Task Scheduler can leave a child alive when the launcher is stopped.
    # Hold a per-user lock in the actual worker, not the PowerShell parent.
    import msvcrt
    with (Path(os.environ['LOCALAPPDATA']) / 'browser-ai-worker.lock').open('a+b') as handle:
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            log.warning('Another Windows browser worker is already running')
            return
        asyncio.run(run_worker())


if __name__ == '__main__':
    main()
