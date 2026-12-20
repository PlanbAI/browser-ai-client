import asyncio
import base64
import time
import pytest
import httpx
from fastapi.testclient import TestClient
from gateway.api import create_app
from gateway.errors import GatewayError
from gateway.router import Router, Routing
from gateway.service import ProviderSlot
from gateway.settings import Settings

TOKEN = 'x'*32
H = {'Authorization':'Bearer '+TOKEN}
A, B = 'deepseek-web', 'gemini-web'

class Fake:
    def __init__(self, answer='ok', error=None):
        self.answer, self.error = answer, error
        self.calls = []
    async def ask(self, prompt):
        self.calls.append(prompt)
        await asyncio.sleep(.01)
        if self.error:
            raise self.error
        return self.answer
    async def close(self):
        pass

def setup(a=None,b=None,**kwargs):
    cfg=Settings(TOKEN,**kwargs)
    slots={A:ProviderSlot(a or Fake('a'),cfg), B:ProviderSlot(b or Fake('b'),cfg)}
    for slot in slots.values():
        slot.state='READY'
        slot.last_success=time.time()
    return Router(slots,cfg),slots

@pytest.mark.parametrize('strategy,model,order,expected',[
    ('fixed',B,None,B),('first_available','auto',None,A),
    ('priority','auto',[B,A],B),('fallback',B,[A],B)])
def test_strategies(strategy,model,order,expected):
    async def run():
        router,slots=setup()
        selected,answer,meta=await router.ask(model,Routing(strategy=strategy,order=order),'p','r')
        assert selected==expected
        assert meta['attempts'][0]['submission']=='completed'
        assert sum(len(s.adapter.calls) for s in slots.values())==1
    asyncio.run(run())

def test_safe_fallback():
    async def run():
        router,slots=setup(a=Fake(error=GatewayError('browser_unavailable','failed',submission='not_submitted')))
        selected,_,meta=await router.ask(A,Routing(strategy='fallback',order=[B]),'p','r')
        assert selected==B and len(meta['attempts'])==2
    asyncio.run(run())

def test_capability_filter_excludes_unsupported_candidates():
    async def run():
        router, slots = setup()
        slots[A].adapter.capabilities = frozenset()
        slots[B].adapter.capabilities = frozenset({'images', 'files'})
        selected, _, _ = await router.ask(
            'auto',
            Routing(strategy='priority', order=[A, B], require_capabilities=['images']),
            'p', 'r',
        )
        assert selected == B
        assert not slots[A].adapter.calls
    asyncio.run(run())

def test_unknown_no_replay():
    async def run():
        router,slots=setup(a=Fake(error=GatewayError('response_timeout','unknown',504)))
        with pytest.raises(GatewayError) as err:
            await router.ask(A,Routing(strategy='fallback',order=[B]),'p','r')
        assert err.value.submission=='unknown'
        assert slots[B].adapter.calls==[]
    asyncio.run(run())

def test_unavailable_and_stale():
    async def run():
        router,slots=setup()
        slots[A].last_success=0
        assert not slots[A].working() and slots[A].status()['state']=='STALE'
        selected,*_=await router.ask('auto',Routing(strategy='first_available'),'p','r')
        assert selected==A
        slots[A].state='AUTH_REQUIRED'
        slots[B].state='AUTH_REQUIRED'
        with pytest.raises(GatewayError,match='No eligible'):
            await router.ask('auto',None,'p','r')
    asyncio.run(run())

def test_busy_skip():
    async def run():
        router,slots=setup()
        await slots[A].lock.acquire()
        slots[A].pending=1
        try:
            assert slots[A].working() and not slots[A].free()
            selected,*_=await router.ask('auto',Routing(strategy='priority',order=[A,B],skip_busy=True),'p','r')
            assert selected==B
        finally:
            slots[A].pending=0
            slots[A].lock.release()
    asyncio.run(run())

def test_concurrent_reservations():
    async def run():
        router,slots=setup()
        results=await asyncio.gather(router.ask('auto',None,'1','1'),router.ask('auto',None,'2','2'))
        assert {r[0] for r in results}=={A,B}
    asyncio.run(run())

def test_invalid_order():
    async def run():
        router,_=setup()
        with pytest.raises(GatewayError) as err:
            await router.ask('auto',Routing(strategy='priority',order=[A,A]),'p','r')
        assert err.value.status==400
    asyncio.run(run())

def test_discovery_and_console():
    with TestClient(create_app(Settings(TOKEN),{'deepseek':Fake('<script>alert(1)</script>')})) as c:
        assert c.get('/v1/models/available').status_code==401
        assert c.get('/v1/models/available',headers=H).json()['data']==[]
        response=c.post('/v1/chat/completions',headers=H,json={'model':A,'messages':[{'role':'user','content':'hello'}]})
        assert response.status_code==200
        assert c.get('/v1/models/available?mode=free',headers=H).json()['data'][0]['id']==A
        assert c.get('/providers',headers=H).json()['perplexity-web']['state']=='DISABLED'
        assert c.get('/providers',headers=H).json()['chatgpt-web']['state']=='DISABLED'
        html=c.get('/test')
        assert html.status_code==200 and TOKEN not in html.text
        assert "frame-ancestors 'none'" in html.headers['content-security-policy']
        script=c.get('/test/app.js').text
        assert 'textContent' in script and 'localStorage' not in script


def test_empty_catalog_auto():
    with TestClient(create_app(Settings(TOKEN),{})) as c:
        r=c.post('/v1/chat/completions',headers=H,json={'model':'auto','messages':[{'role':'user','content':'hello'}]})
        assert r.status_code==503
        assert r.json()['error']['code']=='no_available_provider'

def test_busy_wait_and_release():
    async def run():
        router,slots=setup(queue_timeout=.5)
        for slot in slots.values():
            await slot.lock.acquire()
            slot.pending=1
        async def release():
            await asyncio.sleep(.03)
            slots[B].pending=0
            slots[B].lock.release()
            router.notify()
        try:
            result,_=await asyncio.gather(router.ask('auto',None,'p','r'),release())
            assert result[0]==B
        finally:
            slots[A].pending=0
            slots[A].lock.release()
    asyncio.run(run())


def test_manual_fallback_is_authenticated_and_returns_operator_answer():
    async def run():
        cfg = Settings(TOKEN, enable_manual_fallback=True, manual_timeout=2)
        app = create_app(cfg, {})
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            assert (await client.get('/operator/manual/next')).status_code == 401
            request = asyncio.create_task(client.post(
                '/v1/chat/completions', headers=H,
                json={'model': 'manual-web', 'messages': [{'role': 'user', 'content': 'hello'}]},
            ))
            for _ in range(20):
                job = await client.get('/operator/manual/next', headers=H)
                if job.status_code == 200:
                    break
                await asyncio.sleep(.01)
            assert job.json()['prompt'] == 'hello'
            completed = await client.post('/operator/manual/answer', headers=H,
                                          json={'id': job.json()['id'], 'answer': 'browser answer'})
            assert completed.status_code == 200
            response = await request
            assert response.status_code == 200
            assert response.json()['choices'][0]['message']['content'] == 'browser answer'
    asyncio.run(run())


def test_opt_in_fixed_request_safely_falls_back_to_manual_operator():
    async def run():
        failed = Fake(error=GatewayError('browser_unavailable', 'failed before send',
                                         submission='not_submitted'))
        cfg = Settings(TOKEN, enable_manual_fallback=True, manual_timeout=2)
        app = create_app(cfg, {'deepseek': failed})
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            request = asyncio.create_task(client.post(
                '/v1/chat/completions', headers=H,
                json={'model': A, 'messages': [{'role': 'user', 'content': 'hello'}]},
            ))
            for _ in range(20):
                job = await client.get('/operator/manual/next', headers=H)
                if job.status_code == 200:
                    break
                await asyncio.sleep(.01)
            assert job.json()['prompt'] == 'hello'
            await client.post('/operator/manual/answer', headers=H,
                              json={'id': job.json()['id'], 'answer': 'handled on workstation'})
            response = await request
            assert response.status_code == 200
            body = response.json()
            assert body['model'] == 'manual-web'
            assert body['choices'][0]['message']['content'] == 'handled on workstation'
            assert body['routing']['strategy'] == 'fixed'
            assert [attempt['submission'] for attempt in body['routing']['attempts']] == [
                'not_submitted', 'completed']
    asyncio.run(run())


def test_auto_uses_manual_when_all_listed_providers_are_paused():
    async def run():
        from gateway.manual import ManualAdapter
        cfg = Settings(TOKEN, enable_manual_fallback=True, manual_timeout=2)
        first = Fake(error=GatewayError('auth_required', 'paused', submission='not_submitted'))
        manual = ManualAdapter(timeout=2)
        slots = {A: ProviderSlot(first, cfg), 'manual-web': ProviderSlot(manual, cfg)}
        slots[A].state = 'UI_CHANGED'
        router = Router(slots, cfg)
        request = asyncio.create_task(
            router.ask('auto', Routing(strategy='first_available', order=[A]), 'prompt', 'r'))
        job = None
        for _ in range(50):
            job = await manual.next_job()
            if job:
                break
            await asyncio.sleep(.01)
        assert job and job['prompt'] == 'prompt'
        manual.complete(job['id'], 'operator answer')
        selected, answer, meta = await request
        assert (selected, answer) == ('manual-web', 'operator answer')
        assert meta['attempts'][-1] == {
            'model': 'manual-web', 'code': 'ok', 'submission': 'completed'
        }
        assert first.calls == []
    asyncio.run(run())


def test_auto_does_not_send_unknown_provider_request_to_manual():
    async def run():
        from gateway.manual import ManualAdapter
        cfg = Settings(TOKEN, enable_manual_fallback=True, manual_timeout=2)
        unknown = Fake(error=GatewayError('submission_unknown', 'unknown', submission='unknown'))
        manual = ManualAdapter(timeout=2)
        slots = {A: ProviderSlot(unknown, cfg), 'manual-web': ProviderSlot(manual, cfg)}
        router = Router(slots, cfg)
        with pytest.raises(GatewayError) as err:
            await router.ask('auto', Routing(strategy='first_available', order=[A]),
                             'prompt', 'r')
        assert err.value.code == 'submission_unknown'
        assert err.value.submission == 'unknown'
        assert await manual.next_job() is None
    asyncio.run(run())


def test_manual_operator_can_download_attachment_before_answering():
    async def run():
        operator_headers = {'X-Manual-Operator-Token': '1111'}
        cfg = Settings(TOKEN, enable_manual_fallback=True, manual_timeout=2,
                       manual_operator_token='1111')
        app = create_app(cfg, {})
        transport = httpx.ASGITransport(app=app)
        raw_file = b'%PDF-1.4 manual test'
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            request = asyncio.create_task(client.post(
                '/v1/chat/completions', headers=H,
                json={'model': 'manual-web', 'messages': [{'role': 'user', 'content': [
                    {'type': 'text', 'text': 'describe this'},
                    {'type': 'file', 'file': {'filename': 'report.pdf',
                                               'mime_type': 'application/pdf',
                                               'data': base64.b64encode(raw_file).decode()}},
                ]}]},
            ))
            for _ in range(20):
                job = await client.get('/operator/manual/next', headers=operator_headers)
                if job.status_code == 200:
                    break
                await asyncio.sleep(.01)
            assert job.json()['attachments'] == [{
                'filename': 'report.pdf', 'mime_type': 'application/pdf',
                'capability': 'files', 'size': len(raw_file),
            }]
            unauthorized = await client.get(f"/operator/manual/{job.json()['id']}/attachments/0")
            assert unauthorized.status_code == 401
            assert (await client.get('/v1/models', headers=operator_headers)).status_code == 401
            downloaded = await client.get(
                f"/operator/manual/{job.json()['id']}/attachments/0", headers=operator_headers)
            assert downloaded.status_code == 200
            assert downloaded.content == raw_file
            assert downloaded.headers['content-type'] == 'application/pdf'
            await client.post('/operator/manual/answer', headers=operator_headers,
                              json={'id': job.json()['id'], 'answer': 'document summary'})
            response = await request
            assert response.status_code == 200
            assert response.json()['choices'][0]['message']['content'] == 'document summary'
    asyncio.run(run())


def test_short_manual_operator_token_is_separate_and_rate_limited():
    with TestClient(create_app(
        Settings(TOKEN, enable_manual_fallback=True, manual_operator_token='1111'), {}
    )) as client:
        for _ in range(5):
            assert client.get(
                '/operator/manual/next',
                headers={'X-Manual-Operator-Token': 'wrong'},
            ).status_code == 401
        assert client.get(
            '/operator/manual/next',
            headers={'X-Manual-Operator-Token': '1111'},
        ).status_code == 429
        assert client.get(
            '/v1/models',
            headers={'X-Manual-Operator-Token': '1111'},
        ).status_code == 401


def test_queue_deadline_no_submission():
    async def run():
        router,slots=setup(queue_timeout=.02)
        await slots[A].lock.acquire()
        slots[A].pending=1
        try:
            with pytest.raises(GatewayError) as err:
                await router.ask(A,None,'p','r')
            assert err.value.code=='queue_timeout'
            assert err.value.submission=='not_submitted'
            assert not slots[A].adapter.calls
        finally:
            slots[A].pending=0
            slots[A].lock.release()
    asyncio.run(run())

def test_priority_waits_for_preferred():
    async def run():
        router,slots=setup(queue_timeout=.5)
        await slots[A].lock.acquire()
        slots[A].pending=1
        async def release():
            await asyncio.sleep(.03)
            slots[A].pending-=1
            slots[A].lock.release()
            router.notify()
        result,_=await asyncio.gather(router.ask('auto',Routing(strategy='priority',order=[A,B]),'p','r'),release())
        assert result[0]==A and not slots[B].adapter.calls
    asyncio.run(run())

def test_fallback_skips_unavailable_with_metadata():
    async def run():
        router,slots=setup()
        slots[A].state='AUTH_REQUIRED'
        key,_,meta=await router.ask(A,Routing(strategy='fallback',order=[B]),'p','r')
        assert key==B and not slots[A].adapter.calls
        assert meta['attempts'][0]=={'model':A,'code':'provider_unavailable','submission':'not_submitted'}
    asyncio.run(run())
