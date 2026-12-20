"""Scheduled, fixed-prompt provider checks with persisted per-provider cadence."""
import asyncio
import time

from .errors import GatewayError
from .service import PAUSED

PROBE_PROMPT = 'Reply with exactly: OK'


async def probe_due_slots(slots, interval, *, now=None):
    """Run at most one probe for each due, idle web-provider slot."""
    now = time.time() if now is None else now
    for model, slot in slots.items():
        if (model == 'manual-web' or not getattr(slot.adapter, 'health_probe_enabled', True)
                or not getattr(slot.adapter, 'connected', True)
                or slot.pending or slot.lock.locked()):
            continue
        if slot.last_probe is not None and now - slot.last_probe < interval:
            continue

        # This is a new, harmless health-check request, never a replay of a
        # previous user prompt. It may re-check a provider paused after an
        # earlier ambiguous request, but does not clear the old request's
        # uncertainty for any client.
        slot.last_probe = now
        if slot.state in PAUSED:
            slot.state = 'UNVERIFIED'
            slot.last_error = None
        slot.persist()
        try:
            await slot.ask(PROBE_PROMPT)
        except GatewayError:
            # ProviderSlot persists the typed failure state. Never try the
            # same test prompt again before the next interval.
            continue


async def health_probe_loop(slots, interval):
    while True:
        await probe_due_slots(slots, interval)
        await asyncio.sleep(min(60, interval))
