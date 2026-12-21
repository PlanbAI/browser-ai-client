import asyncio
import base64
import json

import pytest
from fastapi.testclient import TestClient

from gateway.api import create_app
from gateway.errors import GatewayError
from gateway.settings import Settings
from gateway.worker_hub import WindowsWorkerAdapter, WindowsWorkerHub
from gateway.workstation_worker import _handle_job, _worker_config


TOKEN = 'x' * 32
WORKER_TOKEN = 'w' * 40


class FakeWebSocket:
    headers = {'authorization': 'Bearer ' + WORKER_TOKEN}

    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False

    async def accept(self):
        pass

    async def receive_json(self):
        item = await self.incoming.get()
        if item is None:
            raise RuntimeError('closed')
        return item

    async def send_json(self, data):
        self.sent.append(data)

    async def close(self, code=1000):
        self.closed = True


class WorkerSocket:
    def __init__(self):
        self.sent = []

    async def send(self, message):
        self.sent.append(json.loads(message))


class FakeProviderAdapter:
    def __init__(self):
        self.calls = []

    async def ask(self, prompt, attachments=()):
        self.calls.append((prompt, attachments))
        return 'worker answer'


def test_offline_windows_worker_is_confirmed_pre_submission():
    async def run():
        hub = WindowsWorkerHub(WORKER_TOKEN, {'deepseek'})
        with pytest.raises(GatewayError) as err:
            await hub.request('deepseek', 'private prompt', [], 1)
        assert err.value.code == 'worker_offline'
        assert err.value.submission == 'not_submitted'

    asyncio.run(run())


def test_worker_job_success_and_typed_not_submitted_failure():
    async def run():
        hub = WindowsWorkerHub(WORKER_TOKEN, {'deepseek'})
        ws = FakeWebSocket()
        await ws.incoming.put({'type': 'hello', 'providers': ['deepseek']})
        serving = asyncio.create_task(hub.serve(ws))
        while hub.connection is None:
            await asyncio.sleep(0)

        request = asyncio.create_task(hub.request('deepseek', 'prompt', [], 1))
        while len(ws.sent) < 2:
            await asyncio.sleep(0)
        job = ws.sent[1]
        assert job['type'] == 'job' and job['provider'] == 'deepseek'
        await ws.incoming.put({'type': 'result', 'id': job['id'], 'ok': True,
                               'answer': 'answer', 'submission': 'completed'})
        assert await request == 'answer'

        failed = asyncio.create_task(hub.request('deepseek', 'next', [], 1))
        while len(ws.sent) < 3:
            await asyncio.sleep(0)
        second = ws.sent[2]
        await ws.incoming.put({'type': 'result', 'id': second['id'], 'ok': False,
                               'code': 'auth_required', 'submission': 'not_submitted'})
        with pytest.raises(GatewayError) as err:
            await failed
        assert err.value.code == 'auth_required'
        assert err.value.submission == 'not_submitted'
        serving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await serving

    asyncio.run(run())


def test_worker_timeout_is_unknown_and_never_implicitly_retried():
    async def run():
        hub = WindowsWorkerHub(WORKER_TOKEN, {'deepseek'})
        ws = FakeWebSocket()
        await ws.incoming.put({'type': 'hello', 'providers': ['deepseek']})
        serving = asyncio.create_task(hub.serve(ws))
        while hub.connection is None:
            await asyncio.sleep(0)
        with pytest.raises(GatewayError) as err:
            await hub.request('deepseek', 'prompt', [], .01)
        assert err.value.code == 'submission_unknown'
        assert len([item for item in ws.sent if item.get('type') == 'job']) == 1
        serving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await serving

    asyncio.run(run())


def test_worker_auth_and_status_are_separate_from_browser_readiness():
    cfg = Settings(TOKEN, windows_worker_token=WORKER_TOKEN,
                   windows_worker_providers=('deepseek',))
    app = create_app(cfg)
    with TestClient(app) as client:
        with client.websocket_connect('/workers/v1/connect',
                                      headers={'Authorization': 'Bearer ' + WORKER_TOKEN}) as ws:
            ws.send_json({'type': 'hello', 'providers': ['deepseek']})
            assert ws.receive_json() == {'type': 'ready', 'providers': ['deepseek']}
            response = client.get('/providers', headers={'Authorization': 'Bearer ' + TOKEN})
            provider = response.json()['deepseek-windows-web']
            assert provider['worker_connected'] is True
            assert provider['working'] is False
            assert provider['routable'] is True
            assert app.state.worker_hub.providers == frozenset({'deepseek'})


def test_worker_registration_does_not_trigger_a_health_prompt():
    adapter = WindowsWorkerAdapter('deepseek', WindowsWorkerHub(WORKER_TOKEN, {'deepseek'}))
    assert adapter.health_probe_enabled is False


def test_workstation_worker_validates_and_preserves_attachments():
    async def run():
        socket = WorkerSocket()
        adapter = FakeProviderAdapter()
        file_data = b'\x89PNG worker fixture'
        message = {'id': 'request-1', 'provider': 'deepseek', 'prompt': 'inspect',
                   'attachments': [{'filename': 'photo.png', 'mime_type': 'image/png',
                                    'data': base64.b64encode(file_data).decode()}]}
        await _handle_job(socket, message, {'deepseek': adapter})
        assert socket.sent[0] == {'type': 'accepted', 'id': 'request-1'}
        assert socket.sent[1]['ok'] is True
        prompt, attachments = adapter.calls[0]
        assert prompt == 'inspect'
        assert attachments[0][0] == 'images'
        assert attachments[0][1]['buffer'] == file_data

    asyncio.run(run())


def test_worker_config_accepts_explicit_chrome_extension_profile(tmp_path, monkeypatch):
    ca_file = tmp_path / 'gateway-cert.pem'
    ca_file.write_text('test certificate')
    for key, value in {
        'WORKER_GATEWAY_WS_URL': 'wss://localhost:18001/workers/v1/connect',
        'WINDOWS_WORKER_TOKEN': WORKER_TOKEN,
        'WINDOWS_WORKER_PROVIDERS': 'deepseek,gemini',
        'WORKER_CA_FILE': str(ca_file),
        'CHROME_USER_DATA_DIR': str(tmp_path),
        'CHROME_PROFILE_DIRECTORY': 'Profile 3',
        'WORKER_CHROME_CONNECTION': 'extension',
    }.items():
        monkeypatch.setenv(key, value)

    config = _worker_config()
    assert config[4:] == (tmp_path, 'Profile 3', 'extension')


def test_worker_config_rejects_unknown_chrome_connection_mode(tmp_path, monkeypatch):
    ca_file = tmp_path / 'gateway-cert.pem'
    ca_file.write_text('test certificate')
    for key, value in {
        'WORKER_GATEWAY_WS_URL': 'wss://localhost:18001/workers/v1/connect',
        'WINDOWS_WORKER_TOKEN': WORKER_TOKEN,
        'WINDOWS_WORKER_PROVIDERS': 'deepseek',
        'WORKER_CA_FILE': str(ca_file),
        'CHROME_USER_DATA_DIR': str(tmp_path),
        'WORKER_CHROME_CONNECTION': 'unknown',
    }.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(RuntimeError, match='WORKER_CHROME_CONNECTION'):
        _worker_config()
