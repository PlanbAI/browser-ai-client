import asyncio
from .errors import GatewayError


class ProviderSlot:
    """One active job per account, bounded waiters, no automatic retries."""
    def __init__(self, adapter, settings):
        self.adapter, self.settings = adapter, settings
        self.lock = asyncio.Lock()
        self.pending = 0
        self.state = 'UNVERIFIED'
        self.last_error = None
        self.completed = 0

    def status(self):
        return {'state': 'BUSY' if self.lock.locked() else self.state,
                'queued': max(0, self.pending - int(self.lock.locked())),
                'last_error': self.last_error, 'completed': self.completed}

    async def ask(self, prompt):
        if self.pending >= self.settings.max_pending + 1:
            raise GatewayError('queue_full', 'Provider queue full', 429)
        self.pending += 1
        acquired = False
        try:
            try:
                async with asyncio.timeout(self.settings.queue_timeout):
                    await self.lock.acquire()
                    acquired = True
            except TimeoutError:
                raise GatewayError('queue_timeout', 'Request expired before submission', 503) from None
            if self.state in {'AUTH_REQUIRED', 'CHALLENGE_REQUIRED', 'RATE_LIMITED', 'UI_CHANGED', 'SUBMISSION_UNKNOWN', 'RESPONSE_TIMEOUT', 'UNEXPECTED_NAVIGATION'}:
                raise GatewayError('provider_paused', 'Provider paused; inspect and restart gateway', 503)
            try:
                # Bound the entire call, including navigation and cleanup.
                answer = await asyncio.wait_for(self.adapter.ask(prompt), self.settings.response_timeout + 90)
            except GatewayError as exc:
                self.state, self.last_error = exc.code.upper(), exc.code
                raise
            except (TimeoutError, asyncio.CancelledError) as exc:
                self.state, self.last_error = 'SUBMISSION_UNKNOWN', 'submission_unknown'
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise GatewayError('submission_unknown', 'Request deadline exceeded; inspect before retrying', 504) from None
            except Exception:
                self.state, self.last_error = 'SUBMISSION_UNKNOWN', 'submission_unknown'
                raise GatewayError('submission_unknown', 'Unexpected failure; inspect before retrying', 502) from None
            self.state, self.last_error = 'READY', None
            self.completed += 1
            return answer
        finally:
            if acquired:
                self.lock.release()
            self.pending -= 1
