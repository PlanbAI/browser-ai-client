import asyncio
import time
import pytest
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
