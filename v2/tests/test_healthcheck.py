import asyncio

from fastapi.testclient import TestClient

from gateway.api import create_app
from gateway.errors import GatewayError
from gateway.healthcheck import PROBE_PROMPT, probe_due_slots
from gateway.manual import ManualAdapter
from gateway.service import ProviderSlot
from gateway.settings import Settings


TOKEN = 'x' * 32


class Fake:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def ask(self, prompt):
        self.calls.append(prompt)
        if self.error:
            raise self.error
        return 'OK'

    async def close(self):
        pass


def test_daily_probe_refreshes_paused_provider_and_persists_cadence():
    async def run():
        cfg = Settings(TOKEN)
        fake = Fake()
        slot = ProviderSlot(fake, cfg)
        slot.state = 'SUBMISSION_UNKNOWN'
        persisted = []
        slot.persist = lambda: persisted.append(slot.last_probe)

        await probe_due_slots({'deepseek-web': slot}, 86400, now=1000)
        assert fake.calls == [PROBE_PROMPT]
        assert slot.state == 'READY'
        assert slot.last_probe == 1000
        assert persisted == [1000, 1000]

        await probe_due_slots({'deepseek-web': slot}, 86400, now=1000 + 86399)
        assert fake.calls == [PROBE_PROMPT]
        await probe_due_slots({'deepseek-web': slot}, 86400, now=1000 + 86400)
        assert fake.calls == [PROBE_PROMPT, PROBE_PROMPT]

    asyncio.run(run())


def test_unknown_daily_probe_is_not_repeated_within_interval():
    async def run():
        cfg = Settings(TOKEN)
        fake = Fake(GatewayError('submission_unknown', 'unknown', submission='unknown'))
        slot = ProviderSlot(fake, cfg)
        slot.state = 'UI_CHANGED'

        await probe_due_slots({'deepseek-web': slot}, 86400, now=2000)
        await probe_due_slots({'deepseek-web': slot}, 86400, now=2001)
        assert fake.calls == [PROBE_PROMPT]
        assert slot.state == 'SUBMISSION_UNKNOWN'
        assert slot.last_probe == 2000

    asyncio.run(run())


def test_daily_probe_skips_manual_adapter_and_busy_provider():
    async def run():
        cfg = Settings(TOKEN)
        fake = Fake()
        slot = ProviderSlot(fake, cfg)
        manual = ProviderSlot(ManualAdapter(), cfg)
        await slot.lock.acquire()
        try:
            await probe_due_slots({'deepseek-web': slot, 'manual-web': manual},
                                  86400, now=3000)
            assert fake.calls == []
            assert slot.last_probe is None
            assert manual.last_probe is None
        finally:
            slot.lock.release()

    asyncio.run(run())


def test_enabled_probe_lifespan_starts_and_stops_cleanly():
    cfg = Settings(TOKEN, enable_health_probes=True)
    with TestClient(create_app(cfg, {})) as client:
        assert client.get('/health').status_code == 200
