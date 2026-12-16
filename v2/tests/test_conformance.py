"""Offline conformance tests for FR-01 through FR-05 gateway behavior."""
import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from gateway.api import create_app
from gateway.errors import GatewayError
from gateway.router import Router, Routing
from gateway.service import ProviderSlot
from gateway.settings import Settings

TOKEN = 'c' * 32
H = {'Authorization': 'Bearer ' + TOKEN}
A, B, C = 'deepseek-web', 'gemini-web', 'kimi-web'
REQ = {'model': A, 'messages': [{'role': 'user', 'content': 'hello'}]}


class Fake:
    def __init__(self, answer='ok', error=None, error_once=False, delay=0.0):
        self.answer = answer
        self.error = error
        self.error_once = error_once
        self.delay = delay
        self.calls = []
        self.failed_once = False
        self.active = self.peak = 0

    async def ask(self, prompt):
        self.calls.append(prompt)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.error and (not self.error_once or not self.failed_once):
                self.failed_once = True
                raise self.error
            return self.answer
        finally:
            self.active -= 1

    async def close(self):
        pass


def ready_slots(names=(A, B), cfg=None, **adapters):
    cfg = cfg or Settings(TOKEN)
    slots = {}
    for key in names:
        provider = key.removesuffix('-web')
        slots[key] = ProviderSlot(adapters.get(provider, Fake(key)), cfg)
    for slot in slots.values():
        slot.state = 'READY'
        slot.last_success = time.time()
    return Router(slots, cfg), slots


@pytest.mark.parametrize('method,path', [
    ('get', '/v1/models'),
    ('get', '/v1/models/available'),
    ('get', '/providers'),
    ('post', '/v1/chat/completions'),
])
def test_all_protected_endpoints_require_token(method, path):
    fake = Fake()
    app = create_app(Settings(TOKEN), {'deepseek': fake})
    with TestClient(app) as client:
        for headers in ({}, {'Authorization': 'Bearer wrong'}, {'Authorization': TOKEN}):
            kwargs = {'headers': headers}
            if method == 'post':
                kwargs['json'] = REQ
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 401
            assert response.json()['error']['code'] == 'unauthorized'
            assert response.json()['error']['submission'] == 'not_submitted'
        assert fake.calls == []
        health = client.get('/health')
        assert health.status_code == 200 and health.json()['status'] == 'ok'


@pytest.mark.parametrize('messages', [
    [{'role': 'user', 'content': '   '}],
    [{'role': 'user', 'content': 'hello'}, {'role': 'user', 'content': '\n\t '}],
])
def test_whitespace_final_prompt_is_rejected_even_with_history(messages):
    fake = Fake()
    with TestClient(create_app(Settings(TOKEN), {'deepseek': fake})) as client:
        response = client.post('/v1/chat/completions', headers=H,
                               json={'model': A, 'messages': messages})
        assert response.status_code == 400
        assert response.json()['error']['code'] == 'invalid_request'
        assert response.json()['error']['submission'] == 'not_submitted'
        assert fake.calls == []


def test_prompt_too_large_rejected_without_submission():
    fake = Fake()
    cfg = Settings(TOKEN, max_prompt_chars=10)
    with TestClient(create_app(cfg, {'deepseek': fake})) as client:
        response = client.post('/v1/chat/completions', headers=H,
                               json={'model': A, 'messages': [{'role': 'user', 'content': 'x' * 11}]})
        assert response.status_code == 413
        assert response.json()['error']['code'] == 'prompt_too_large'
        assert response.json()['error']['submission'] == 'not_submitted'
        assert fake.calls == []


def test_validation_and_routing_errors_include_safe_metadata():
    with TestClient(create_app(Settings(TOKEN), {})) as client:
        no_provider = client.post('/v1/chat/completions', headers=H,
                                  json={'model': 'auto', 'messages': [{'role': 'user', 'content': 'SECRET-PROMPT'}]})
        assert no_provider.status_code == 503
        error = no_provider.json()['error']
        assert error['code'] == 'no_available_provider'
        assert error['submission'] == 'not_submitted'
        assert error['routing']['strategy'] == 'first_available'
        assert error['routing']['attempts'] == []
        assert error['routing']['request_id'].startswith('chatcmpl-')
        assert 'SECRET-PROMPT' not in json.dumps(error)
        assert TOKEN not in json.dumps(error)

        model_error = client.post('/v1/chat/completions', headers=H,
                                  json={'model': 'missing-model', 'messages': [{'role': 'user', 'content': 'hello'}]})
        assert model_error.status_code == 404
        assert model_error.json()['error']['code'] == 'model_not_found'
        assert model_error.json()['error']['routing']['strategy'] == 'fixed'


def test_routing_metadata_excludes_prompt_answer_and_token():
    with TestClient(create_app(Settings(TOKEN), {'deepseek': Fake('SECRET-ANSWER')})) as client:
        response = client.post('/v1/chat/completions', headers=H,
                               json={'model': A, 'messages': [{'role': 'user', 'content': 'SECRET-PROMPT'}]})
        assert response.status_code == 200
        routing = json.dumps(response.json()['routing'])
        assert 'SECRET-PROMPT' not in routing
        assert 'SECRET-ANSWER' not in routing
        assert TOKEN not in routing
        assert response.json()['routing']['selected'] == A
        assert response.json()['routing']['attempts'] == [
            {'model': A, 'code': 'ok', 'submission': 'completed'}]


def test_enabled_web_providers_include_four_supported_adapters():
    from gateway.providers import PROVIDERS
    names = ('deepseek', 'gemini', 'perplexity', 'chatgpt')
    assert set(names) <= PROVIDERS.keys()
    adapters = {name: Fake() for name in names}
    cfg = Settings(TOKEN, providers=names)
    with TestClient(create_app(cfg, adapters)) as client:
        models = client.get('/v1/models', headers=H).json()['data']
        assert [m['id'] for m in models] == ['deepseek-web', 'gemini-web', 'perplexity-web', 'chatgpt-web']
        states = client.get('/providers', headers=H).json()
        for name in names:
            assert states[name + '-web']['enabled'] is True
            assert states[name + '-web']['implemented'] is True
            assert states[name + '-web']['state'] == 'UNVERIFIED'


def test_discovery_does_not_probe_providers_and_reports_transitions():
    fake = Fake(error=GatewayError('auth_required', 'Manual sign-in required'), error_once=True)
    cfg = Settings(TOKEN, providers=('deepseek',))
    with TestClient(create_app(cfg, {'deepseek': fake})) as client:
        initial = client.get('/providers', headers=H).json()
        assert initial[A]['state'] == 'UNVERIFIED' and initial[A]['status'] == 'UNVERIFIED'
        assert initial[A]['working'] is False and initial[A]['free'] is False
        assert initial[A]['queued'] == 0 and initial[A]['queue_size'] == 0
        assert initial[A]['verified'] is False
        assert initial[A]['freshness_seconds'] == cfg.health_ttl
        assert initial['deepseek-web']['last_success'] is None
        assert initial['chatgpt-web']['state'] == 'DISABLED'
        assert initial['perplexity-web']['state'] == 'DISABLED' and initial['perplexity-web']['implemented'] is True
        assert initial[A]['enabled'] is True
        assert initial['gemini-web']['state'] == 'DISABLED' and initial['gemini-web']['implemented'] is True
        assert initial['kimi-web']['state'] == 'NOT_IMPLEMENTED' and initial['kimi-web']['implemented'] is False
        assert fake.calls == []

        assert client.get('/v1/models', headers=H).json()['data'][0]['id'] == A
        assert client.get('/v1/models/available?mode=working', headers=H).json()['data'] == []
        assert client.get('/v1/models/available?mode=free', headers=H).json()['data'] == []

        failed = client.post('/v1/chat/completions', headers=H, json=REQ)
        assert failed.status_code == 503
        assert failed.json()['error']['code'] == 'auth_required'
        assert fake.calls == ['hello']
        after_failure = client.get('/providers', headers=H).json()[A]
        assert after_failure['state'] == 'AUTH_REQUIRED'
        assert after_failure['last_error'] == 'auth_required'
        assert after_failure['working'] is False and after_failure['free'] is False
        assert 'Manual sign-in' not in json.dumps(after_failure)
        assert client.get('/v1/models/available', headers=H).json()['data'] == []

    recovered = Fake()
    with TestClient(create_app(cfg, {'deepseek': recovered})) as client:
        ok = client.post('/v1/chat/completions', headers=H, json=REQ)
        assert ok.status_code == 200
        status = client.get('/providers', headers=H).json()[A]
        assert status['state'] == 'READY' and status['working'] is True
        assert status['free'] is True and status['busy'] is False
        assert status['last_success'] is not None and status['last_check'] is not None
        assert status['completed'] == 1 and status['last_error'] is None
        assert [m['id'] for m in client.get('/v1/models/available?mode=working', headers=H).json()['data']] == [A]
        assert [m['id'] for m in client.get('/v1/models/available?mode=free', headers=H).json()['data']] == [A]


def test_provider_status_busy_queued_stale_and_freshness():
    async def run():
        now = time.time()
        slot = ProviderSlot(Fake(), Settings(TOKEN, health_ttl=10))
        assert slot.status()['state'] == 'UNVERIFIED'
        assert slot.working() is False and slot.free() is False
        slot.state = 'READY'
        slot.last_success = now
        status = slot.status()
        assert status['working'] is True and status['free'] is True
        assert status['busy'] is False and status['queue_size'] == 0

        await slot.lock.acquire()
        slot.pending = 2
        try:
            status = slot.status()
            assert status['working'] is True and status['status'] == 'BUSY'
            assert status['free'] is False and status['busy'] is True
            assert status['queued'] == 1 and status['queue_size'] == 1
        finally:
            slot.pending = 0
            slot.lock.release()

        slot.last_success = now - 11
        status = slot.status()
        assert status['state'] == 'STALE' and status['status'] == 'STALE'
        assert status['working'] is False and status['free'] is False
        assert status['verified'] is False

    asyncio.run(run())


def test_router_invalid_configured_orders_and_strategy():
    cfg = Settings(TOKEN)
    slots = {A: ProviderSlot(Fake(), cfg)}
    with pytest.raises(RuntimeError):
        Router({A: ProviderSlot(Fake(), cfg)}, Settings(TOKEN, default_order=(A, A)))
    with pytest.raises(RuntimeError):
        Router({A: ProviderSlot(Fake(), cfg)}, Settings(TOKEN, fallback_order=('missing-web',)))
    with pytest.raises(RuntimeError):
        Router(slots, Settings(TOKEN, default_strategy='fixed'))


@pytest.mark.parametrize('model,routing,status,code', [
    ('auto', {'strategy': 'fixed'}, 400, 'invalid_routing'),
    ('auto', {'strategy': 'fallback'}, 400, 'invalid_routing'),
    (A, {'strategy': 'first_available'}, 400, 'invalid_routing'),
    (A, {'strategy': 'priority'}, 400, 'invalid_routing'),
    ('missing', {'strategy': 'fixed'}, 404, 'model_not_found'),
    ('missing', {'strategy': 'fallback', 'order': [B]}, 404, 'model_not_found'),
    (A, {'strategy': 'fixed', 'order': [A]}, 400, 'invalid_routing'),
    (A, {'strategy': 'fixed', 'skip_busy': True}, 400, 'invalid_routing'),
    ('auto', {'strategy': 'first_available', 'skip_busy': True}, 400, 'invalid_routing'),
    ('auto', {'strategy': 'first_available', 'order': []}, 400, 'invalid_routing'),
    ('auto', {'strategy': 'priority', 'order': []}, 400, 'invalid_routing'),
    ('auto', {'strategy': 'priority', 'order': ['missing-web']}, 400, 'invalid_routing'),
    (A, {'strategy': 'fallback', 'order': []}, 400, 'invalid_routing'),
    (A, {'strategy': 'fallback', 'order': [A]}, 400, 'invalid_routing'),
    (A, {'strategy': 'fallback', 'order': [B, B]}, 400, 'invalid_routing'),
    (A, {'strategy': 'fallback', 'order': ['missing-web']}, 400, 'invalid_routing'),
])
def test_invalid_routing_combinations(model, routing, status, code):
    router, slots = ready_slots()
    with pytest.raises(GatewayError) as err:
        asyncio.run(router.ask(model, Routing(**routing), 'p', 'r'))
    assert err.value.status == status and err.value.code == code
    assert err.value.submission == 'not_submitted'
    assert err.value.routing['request_id'] == 'r'
    assert all(not slot.adapter.calls for slot in slots.values())


def test_first_available_order_prefers_first_idle_and_honors_list():
    async def run():
        router, slots = ready_slots()
        selected, _, _ = await router.ask('auto', Routing(strategy='first_available', order=[B, A]), 'p', 'r')
        assert selected == B and slots[B].adapter.calls == ['p'] and slots[A].adapter.calls == []

        slots[B].state = 'AUTH_REQUIRED'
        slots[A].adapter.calls.clear()
        with pytest.raises(GatewayError) as err:
            await router.ask('auto', Routing(strategy='first_available', order=[B]), 'p', 'r')
        assert err.value.code == 'no_available_provider'
        assert slots[A].adapter.calls == []

    asyncio.run(run())


def test_priority_skip_busy_waits_for_release_and_strict_priority_times_out():
    async def run():
        router, slots = ready_slots(cfg=Settings(TOKEN, queue_timeout=0.4))
        for slot in slots.values():
            await slot.lock.acquire()
            slot.pending = 1

        async def release_b():
            await asyncio.sleep(0.03)
            slots[B].pending = 0
            slots[B].lock.release()
            router.notify()

        try:
            result, _ = await asyncio.gather(
                router.ask('auto', Routing(strategy='priority', order=[A, B], skip_busy=True), 'p', 'r'),
                release_b())
            assert result[0] == B and slots[B].adapter.calls == ['p'] and slots[A].adapter.calls == []
        finally:
            if slots[A].lock.locked():
                slots[A].pending = 0
                slots[A].lock.release()
            if slots[B].lock.locked():
                slots[B].pending = 0
                slots[B].lock.release()

        strict_router, strict_slots = ready_slots(cfg=Settings(TOKEN, queue_timeout=0.05))
        await strict_slots[A].lock.acquire()
        strict_slots[A].pending = 1
        try:
            with pytest.raises(GatewayError) as err:
                await strict_router.ask('auto', Routing(strategy='priority', order=[A, B], skip_busy=False), 'p', 'r')
            assert err.value.code == 'queue_timeout'
            assert err.value.submission == 'not_submitted'
            assert strict_slots[A].adapter.calls == [] and strict_slots[B].adapter.calls == []
        finally:
            strict_slots[A].pending = 0
            strict_slots[A].lock.release()

    asyncio.run(run())


def test_fallback_waits_for_busy_preferred_unless_skip_busy():
    async def run():
        router, slots = ready_slots(cfg=Settings(TOKEN, queue_timeout=0.4))
        await slots[A].lock.acquire()
        slots[A].pending = 1

        async def release_a():
            await asyncio.sleep(0.03)
            slots[A].pending = 0
            slots[A].lock.release()
            router.notify()

        try:
            result, _ = await asyncio.gather(
                router.ask(A, Routing(strategy='fallback', order=[B]), 'p', 'r'), release_a())
            assert result[0] == A and slots[A].adapter.calls == ['p'] and slots[B].adapter.calls == []
        finally:
            if slots[A].lock.locked():
                slots[A].pending = 0
                slots[A].lock.release()

        await slots[A].lock.acquire()
        slots[A].pending = 1
        try:
            selected, _, meta = await router.ask(A, Routing(strategy='fallback', order=[B], skip_busy=True), 'p', 'r')
            assert selected == B and slots[A].adapter.calls == ['p'] and slots[B].adapter.calls == ['p']
            assert meta['attempts'][-1] == {'model': B, 'code': 'ok', 'submission': 'completed'}
        finally:
            slots[A].pending = 0
            slots[A].lock.release()

    asyncio.run(run())


def test_fallback_only_uses_explicit_list_and_queue_rejection_is_safe():
    async def run():
        cfg = Settings(TOKEN, max_pending=1)
        router, slots = ready_slots(names=(A, B, C), cfg=cfg)
        slots[A].state = 'AUTH_REQUIRED'
        slots[B].state = 'RATE_LIMITED'
        with pytest.raises(GatewayError) as err:
            await router.ask(A, Routing(strategy='fallback', order=[B]), 'p', 'r')
        assert err.value.code == 'no_available_provider'
        assert all(not slot.adapter.calls for slot in slots.values())

        router2, slots2 = ready_slots(names=(A, B), cfg=cfg)
        await slots2[A].lock.acquire()
        slots2[A].pending = 2
        try:
            selected, _, meta = await router2.ask(A, Routing(strategy='fallback', order=[B]), 'p', 'r')
            assert selected == B and slots2[A].adapter.calls == [] and slots2[B].adapter.calls == ['p']
            assert meta['attempts'] == [
                {'model': A, 'code': 'queue_full', 'submission': 'not_submitted'},
                {'model': B, 'code': 'ok', 'submission': 'completed'},
            ]
        finally:
            slots2[A].pending = 0
            slots2[A].lock.release()

    asyncio.run(run())


def test_priority_and_first_available_never_use_candidates_outside_list():
    async def run():
        router, slots = ready_slots(names=(A, B, C))
        slots[B].state = 'AUTH_REQUIRED'
        for route in (Routing(strategy='priority', order=[B]),):
            with pytest.raises(GatewayError) as err:
                await router.ask('auto', route, 'p', 'r')
            assert err.value.code == 'no_available_provider'
        slots[B].state = 'READY'
        router2, slots2 = ready_slots(names=(A, B, C))
        slots2[C].state = 'AUTH_REQUIRED'
        with pytest.raises(GatewayError) as err:
            await router2.ask('auto', Routing(strategy='first_available', order=[C]), 'p', 'r')
        assert err.value.code == 'no_available_provider'
        for slot in (*slots.values(), *slots2.values()):
            assert slot.adapter.calls == []

    asyncio.run(run())


def test_pre_submission_failures_attempt_each_candidate_once():
    async def run():
        error_a = GatewayError('browser_unavailable', 'browser failed', submission='not_submitted')
        error_b = GatewayError('browser_unavailable', 'browser failed', submission='not_submitted')
        router, slots = ready_slots(deepseek=Fake(error=error_a), gemini=Fake(error=error_b))
        with pytest.raises(GatewayError) as err:
            await router.ask(A, Routing(strategy='fallback', order=[B]), 'p', 'r')
        assert err.value.code == 'browser_unavailable'
        assert slots[A].adapter.calls == ['p'] and slots[B].adapter.calls == ['p']
        assert err.value.routing['attempts'] == [
            {'model': A, 'code': 'browser_unavailable', 'submission': 'not_submitted'},
            {'model': B, 'code': 'browser_unavailable', 'submission': 'not_submitted'},
        ]
        assert not slots[A].working() and not slots[B].working()

    asyncio.run(run())


def test_uncertain_submission_stops_without_any_replay():
    async def run():
        router, slots = ready_slots(deepseek=Fake(error=GatewayError('response_timeout', 'timeout', 504)))
        with pytest.raises(GatewayError) as err:
            await router.ask(A, Routing(strategy='fallback', order=[B]), 'p', 'r')
        assert err.value.code == 'response_timeout' and err.value.submission == 'unknown'
        assert slots[A].adapter.calls == ['p'] and slots[B].adapter.calls == []
        assert slots[A].state == 'RESPONSE_TIMEOUT' and not slots[A].working()
        assert slots[B].working() and slots[B].free()
        assert err.value.routing['attempts'] == [
            {'model': A, 'code': 'response_timeout', 'submission': 'unknown'}]

    asyncio.run(run())


def test_slot_deadline_marks_unknown_and_releases_lock():
    class Hanging:
        def __init__(self):
            self.calls = 0

        async def ask(self, prompt):
            self.calls += 1
            await asyncio.sleep(5)

        async def close(self):
            pass

    async def run():
        adapter = Hanging()
        slot = ProviderSlot(adapter, Settings(TOKEN, response_timeout=180))
        slot.state = 'READY'
        slot.last_success = time.time()
        loop = asyncio.get_running_loop()
        with pytest.raises(GatewayError) as err:
            await slot.ask('p', total_deadline=loop.time() + 0.03)
        assert err.value.code == 'submission_unknown' and err.value.submission == 'unknown'
        assert adapter.calls == 1
        assert slot.state == 'SUBMISSION_UNKNOWN' and not slot.working()
        assert not slot.lock.locked() and slot.pending == 0
        assert slot.status()['queue_size'] == 0

    asyncio.run(run())


def test_unexpected_adapter_exception_is_unknown_and_pauses_provider():
    class Broken:
        async def ask(self, prompt):
            raise RuntimeError('unexpected')

        async def close(self):
            pass

    async def run():
        slot = ProviderSlot(Broken(), Settings(TOKEN))
        slot.state = 'READY'
        slot.last_success = time.time()
        with pytest.raises(GatewayError) as err:
            await slot.ask('p')
        assert err.value.code == 'submission_unknown' and err.value.submission == 'unknown'
        assert err.value.status == 502
        assert slot.state == 'SUBMISSION_UNKNOWN'
        with pytest.raises(GatewayError) as paused:
            await slot.ask('p')
        assert paused.value.code == 'provider_paused'

    asyncio.run(run())


def test_concurrent_requests_parallel_across_providers_serial_per_provider():
    async def run():
        a = Fake(delay=0.05)
        b = Fake(delay=0.05)
        cfg = Settings(TOKEN, max_pending=2)
        router, slots = ready_slots(cfg=cfg, deepseek=a, gemini=b)
        results = await asyncio.gather(*[
            router.ask('auto', Routing(strategy='first_available'), str(i), str(i)) for i in range(3)
        ])
        assert [r[0] for r in results[:2]] in ([A, B], [B, A]) or {results[0][0], results[1][0]} == {A, B}
        assert {r[0] for r in results} == {A, B}
        assert a.peak == 1 and b.peak == 1
        assert len(a.calls) + len(b.calls) == 3
        assert max(len(a.calls), len(b.calls)) == 2

    asyncio.run(run())


def test_console_assets_have_security_headers_and_use_public_api():
    cfg = Settings(TOKEN, providers=('deepseek',))
    with TestClient(create_app(cfg, {'deepseek': Fake()})) as client:
        for path, media in (('/test', 'text/html'), ('/test/app.js', 'javascript'), ('/test/style.css', 'text/css')):
            response = client.get(path)
            assert response.status_code == 200
            assert media in response.headers['content-type']
            assert response.headers['cache-control'] == 'no-store'
            assert response.headers['x-content-type-options'] == 'nosniff'
            assert response.headers['referrer-policy'] == 'no-referrer'
            assert "frame-ancestors 'none'" in response.headers['content-security-policy']
            assert 'access-control-allow-origin' not in response.headers
            assert TOKEN not in response.text

        script = client.get('/test/app.js').text
        for endpoint in ('/v1/models', '/providers', '/v1/models/available?mode=working',
                         '/v1/models/available?mode=free', '/v1/chat/completions'):
            assert endpoint in script
        for forbidden in ('localStorage', 'sessionStorage', 'indexedDB', 'document.cookie',
                          'innerHTML', 'eval('):
            assert forbidden not in script
        assert 'textContent' in script and 'YOUR_GATEWAY_TOKEN' in script
        options = client.options('/test', headers={'Origin': 'https://example.invalid',
                                                    'Access-Control-Request-Method': 'GET'})
        assert 'access-control-allow-origin' not in options.headers
        assert 'access-control-allow-origin' not in client.get('/providers', headers=H).headers

        # The console has an explicit copy-response control and surfaces routing attempts.
        assert 'copyresponse' in script and 'attempts:' in script
        html = client.get('/test').text
        assert 'id="token" type="password"' in html
        assert 'id="showtoken" type="checkbox"' in html
        assert "el('showtoken').addEventListener('change'" in script
        assert "el('token').type = el('showtoken').checked ? 'text' : 'password'" in script
