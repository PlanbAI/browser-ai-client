import asyncio

from fastapi.testclient import TestClient

from gateway.api import create_app
from gateway.errors import GatewayError
from gateway.settings import Settings

TOKEN = 'x' * 32
HEADERS = {'Authorization': 'Bearer ' + TOKEN}


class Fake:
    def __init__(self, fail=False):
        self.fail = fail

    async def ask(self, prompt):
        if self.fail:
            raise GatewayError('auth_required', 'Manual sign-in required', submission='not_submitted')
        return 'ok'

    async def close(self):
        pass


def test_persist_pause_and_reset(tmp_path):
    cfg = Settings(TOKEN, providers=('deepseek',), status_path=tmp_path / 'status.json')
    with TestClient(create_app(cfg, {'deepseek': Fake(fail=True)})) as client:
        response = client.post('/v1/chat/completions', headers=HEADERS,
                               json={'model': 'deepseek-web', 'messages': [{'role': 'user', 'content': 'hello'}]})
        assert response.json()['error']['code'] == 'auth_required'
    with TestClient(create_app(cfg, {'deepseek': Fake()})) as client:
        state = client.get('/providers', headers=HEADERS).json()['deepseek-web']
        assert state['state'] == 'AUTH_REQUIRED' and state['routable'] is False
        assert client.post('/providers/deepseek-web/reset').status_code == 401
        assert client.post('/providers/deepseek-web/reset', headers=HEADERS).json()['state'] == 'UNVERIFIED'
    with TestClient(create_app(cfg, {'deepseek': Fake()})) as client:
        assert client.get('/providers', headers=HEADERS).json()['deepseek-web']['routable'] is True
        assert client.get('/v1/models/available?mode=routable', headers=HEADERS).json()['data'][0]['id'] == 'deepseek-web'


def test_auto_uses_unverified_on_real_request():
    cfg = Settings(TOKEN, providers=('deepseek',))
    with TestClient(create_app(cfg, {'deepseek': Fake()})) as client:
        state = client.get('/providers', headers=HEADERS).json()['deepseek-web']
        assert not state['verified'] and state['routable']
        response = client.post('/v1/chat/completions', headers=HEADERS,
                               json={'model': 'auto', 'messages': [{'role': 'user', 'content': 'hello'}]})
        assert response.status_code == 200
        assert client.get('/providers', headers=HEADERS).json()['deepseek-web']['working']
