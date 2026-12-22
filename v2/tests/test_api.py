import asyncio
import pytest
from fastapi.testclient import TestClient
from gateway.api import create_app
from gateway.errors import GatewayError
from gateway.providers import PROVIDERS
from gateway.settings import Settings
from gateway.service import ProviderSlot

TOKEN = 'a' * 32
HEADERS = {'Authorization': 'Bearer ' + TOKEN}
REQ = {'model': 'deepseek-web', 'messages': [{'role': 'user', 'content': 'hello'}]}

class Fake:
    def __init__(self, fail=None):
        self.fail = fail
        self.prompts = []
        self.attachments = []
        self.active = self.peak = 0
        self.capabilities = frozenset({'images', 'files'})
    async def ask(self, prompt, attachments=()):
        self.prompts.append(prompt)
        self.attachments.append(attachments)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(.01)
            if self.fail:
                raise self.fail
            return 'answer'
        finally:
            self.active -= 1
    async def close(self):
        pass

@pytest.fixture
def api():
    f = Fake()
    with TestClient(create_app(Settings(TOKEN), {'deepseek': f})) as c:
        yield c, f

def test_health(api):
    c, _ = api
    assert c.get('/health').json()['version'] == '2.0.0'


@pytest.mark.parametrize('limited,other', [('images', 'files'), ('files', 'images')])
def test_attachment_limit_is_scoped_and_persists(tmp_path, limited, other):
    settings = Settings(TOKEN, status_path=tmp_path / 'status.json', perplexity_images_enabled=True)
    parts = {
        'images': {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,eA=='}},
        'files': {'type': 'file', 'file': {'filename': 'doc.txt', 'data': 'eA=='}},
    }

    def request(kind):
        return {'model': 'perplexity-web', 'messages': [{'role': 'user', 'content': [parts[kind]]}]}

    f = Fake()
    text = dict(REQ, model='perplexity-web')
    with TestClient(create_app(settings, {'perplexity': f})) as c:
        assert c.post('/v1/chat/completions', headers=HEADERS, json=text).is_success
        f.fail = GatewayError('attachment_rate_limited', 'quota', submission='not_submitted')
        assert c.post('/v1/chat/completions', headers=HEADERS, json=request(limited)).status_code == 429
        state = c.get('/providers', headers=HEADERS).json()['perplexity-web']
        assert state['working'] and set(state['attachment_limits_until']) == {limited}

    fresh = Fake()
    with TestClient(create_app(settings, {'perplexity': fresh, 'gemini': Fake()})) as c:
        assert c.post('/v1/chat/completions', headers=HEADERS, json=text).is_success
        assert c.post('/v1/chat/completions', headers=HEADERS, json=request(other)).is_success
        assert c.post('/v1/chat/completions', headers=HEADERS, json=request(limited)).status_code == 429
        auto = dict(request(limited), model='auto', routing={
            'strategy': 'priority', 'order': ['perplexity-web', 'gemini-web']})
        assert c.post('/v1/chat/completions', headers=HEADERS, json=auto).json()['model'] == 'gemini-web'
        assert len(fresh.prompts) == 2
        assert c.post('/providers/perplexity-web/reset', headers=HEADERS).json()['attachment_limits_until'] == {}
        assert c.post('/v1/chat/completions', headers=HEADERS, json=request(limited)).is_success

def test_auth(api):
    c, f = api
    assert c.get('/v1/models').status_code == 401
    assert c.post('/v1/chat/completions', json=REQ).status_code == 401
    assert f.prompts == []

def test_models(api):
    c, _ = api
    assert c.get('/v1/models', headers=HEADERS).json()['data'][0]['id'] == 'deepseek-web'

def test_completion(api):
    c, f = api
    r = c.post('/v1/chat/completions', json=REQ, headers=HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()['choices'][0]['message']['content'] == 'answer'
    assert f.prompts == ['hello']

def test_image_attachment_and_capability_routing(api):
    c, f = api
    import base64
    image = base64.b64encode(b'x' * 400_000).decode()
    r = c.post('/v1/chat/completions', headers=HEADERS, json={
        'model': 'deepseek-web',
        'messages': [{'role': 'user', 'content': [
            {'type': 'text', 'text': 'describe'},
            {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + image}},
        ]}],
    })
    assert r.status_code == 200, r.text
    assert f.prompts == ['describe']
    assert len(f.attachments[0][0][1]['buffer']) == 400_000
    assert f.attachments[0][0][1]['filename'] == 'image.png'

def test_required_capability_rejects_unsupported_model(api):
    c, f = api
    f.capabilities = frozenset()
    r = c.post('/v1/chat/completions', headers=HEADERS, json={
        'model': 'deepseek-web', 'routing': {'strategy': 'fixed', 'require_capabilities': ['files']},
        'messages': [{'role': 'user', 'content': 'hello'}],
    })
    assert r.status_code == 400
    assert r.json()['error']['code'] == 'unsupported_capability'
    assert f.prompts == []


@pytest.mark.parametrize('part', [
    {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,eA=='}},
    {'type': 'file', 'file': {'filename': 'photo.PNG', 'data': 'eA=='}},
    {'type': 'file', 'file': {'filename': 'photo', 'mime_type': 'image/jpeg', 'data': 'eA=='}},
])
def test_perplexity_image_policy_before_dispatch(part):
    cfg = Settings(TOKEN, windows_worker_providers=('perplexity',), windows_worker_token='w' * 32)
    perplexity, gemini = Fake(), Fake()
    with TestClient(create_app(cfg, {'perplexity': perplexity, 'gemini': gemini})) as c:
        catalog = {m['id']: m['capabilities'] for m in c.get('/v1/models', headers=HEADERS).json()['data']}
        messages = [{'role': 'user', 'content': [part]}]
        for alias in ('perplexity-web', 'perplexity-windows-web'):
            assert catalog[alias] == ['files']
            r = c.post('/v1/chat/completions', headers=HEADERS, json={'model': alias, 'messages': messages})
            assert r.status_code == 400
            assert r.json()['error']['code'] == 'unsupported_capability'
            assert r.json()['error']['submission'] == 'not_submitted'
        r = c.post('/v1/chat/completions', headers=HEADERS, json={
            'model': 'auto', 'messages': messages,
            'routing': {'strategy': 'priority', 'order': ['perplexity-web', 'gemini-web']}})
        assert r.json()['model'] == 'gemini-web'
        assert not perplexity.prompts and gemini.attachments[0][0][0] == 'images'
        assert c.post('/v1/chat/completions', headers=HEADERS,
                      json=dict(REQ, model='perplexity-web')).is_success


def test_perplexity_image_opt_in(monkeypatch):
    monkeypatch.setenv('GATEWAY_TOKEN', TOKEN)
    monkeypatch.setenv('ENABLED_WEB_PROVIDERS', 'perplexity')
    monkeypatch.setenv('ENABLE_HEALTH_PROBES', '0')
    monkeypatch.setenv('PERPLEXITY_IMAGES_ENABLED', '1')
    with TestClient(create_app(Settings.load())) as c:
        assert 'images' in c.get('/providers', headers=HEADERS).json()['perplexity-web']['capabilities']

def test_history(api):
    c, f = api
    r = c.post('/v1/chat/completions', json={**REQ, 'messages': [{'role': 'system','content':'style'}, *REQ['messages']]}, headers=HEADERS)
    assert r.status_code == 200
    assert 'style' in f.prompts[0] and 'hello' in f.prompts[0]

@pytest.mark.parametrize('change,status', [({'stream':True},400), ({'model':'missing'},404), ({'messages':[]},400), ({'temperature':0.1},400), ({'messages':[{'role':'assistant','content':'hi'}]},400)])
def test_rejections(api, change, status):
    c, f = api
    assert c.post('/v1/chat/completions', json={**REQ, **change}, headers=HEADERS).status_code == status
    assert f.prompts == []

def test_large_body(api):
    c, _ = api
    response = c.post('/v1/chat/completions', headers=HEADERS,
                      json={'model': 'deepseek-web', 'messages': [{'role': 'user', 'content': 'x' * 500_000}]})
    assert response.status_code == 413
    assert response.json()['error']['code'] == 'prompt_too_large'

def test_pause():
    f = Fake(GatewayError('auth_required', 'login'))
    with TestClient(create_app(Settings(TOKEN), {'deepseek':f})) as c:
        for code in ('auth_required', 'provider_paused'):
            r = c.post('/v1/chat/completions', json=REQ, headers=HEADERS)
            assert r.json()['error']['code'] == code
        assert f.prompts == ['hello']
        assert c.get('/providers', headers=HEADERS).json()['deepseek-web']['state'] == 'AUTH_REQUIRED'

def test_serialization_and_parallel_slots():
    async def run():
        a, b = Fake(), Fake()
        x, y = ProviderSlot(a, Settings(TOKEN)), ProviderSlot(b, Settings(TOKEN))
        await asyncio.gather(x.ask('1'), x.ask('2'), y.ask('3'))
        assert a.peak == 1 and a.prompts == ['1','2'] and b.prompts == ['3']
    asyncio.run(run())

def test_queue_full():
    async def run():
        f = Fake()
        x = ProviderSlot(f, Settings(TOKEN,max_pending=1))
        result = await asyncio.gather(x.ask('1'),x.ask('2'),x.ask('3'),return_exceptions=True)
        assert any(isinstance(v,GatewayError) and v.code=='queue_full' for v in result)
        assert x.pending == 0
    asyncio.run(run())
