import asyncio
import time
from .adapter import Adapter
from .errors import GatewayError

ATTACHMENT_COOLDOWN_SECONDS = 15 * 60

PAUSED = {'AUTH_REQUIRED', 'CHALLENGE_REQUIRED', 'RATE_LIMITED', 'UI_CHANGED',
          'SUBMISSION_UNKNOWN', 'RESPONSE_TIMEOUT', 'UNEXPECTED_NAVIGATION', 'BROWSER_UNAVAILABLE'}

class ProviderSlot:
    def __init__(self, adapter: Adapter, settings, notify=lambda: None, persist=lambda: None):
        self.adapter, self.settings, self.notify = adapter, settings, notify
        self.persist = persist
        self.lock = asyncio.Lock()
        self.pending = 0
        self.state = 'UNVERIFIED'
        self.last_error = None
        self.completed = 0
        self.last_success = None
        self.last_check = None
        self.last_probe = None
        self.attachment_limits = {}

    def limited_capabilities(self):
        now = time.time()
        return {kind: until for kind, until in self.attachment_limits.items() if until > now}

    def working(self):
        remote_connected = getattr(self.adapter, 'connected', True)
        return (remote_connected and self.state == 'READY' and self.last_success is not None
                and time.time() - self.last_success <= self.settings.health_ttl)

    def free(self):
        return self.working() and self.pending == 0 and not self.lock.locked()

    def eligible(self):
        return (getattr(self.adapter, 'connected', True)
                and self.state in {'UNVERIFIED', 'READY', 'WORKER_OFFLINE', 'WORKER_DISCONNECTED'})

    def available(self):
        return self.eligible() and self.pending == 0 and not self.lock.locked()

    def status(self):
        working = self.working()
        state = self.state
        if state == 'READY' and not working:
            state = 'STALE'
        elif self.lock.locked() and working:
            state = 'BUSY'
        queued = max(0, self.pending - int(self.lock.locked()))
        result = {'state': state, 'status': state, 'enabled': True, 'implemented': True, 'verified': working,
                  'working': working, 'free': self.free(), 'routable': self.eligible(), 'busy': self.lock.locked(),
                  'queued': queued, 'queue_size': queued,
                  'last_error': self.last_error, 'completed': self.completed,
                  'last_success': self.last_success, 'last_check': self.last_check,
                  'last_probe': self.last_probe,
                  'attachment_limits_until': self.limited_capabilities(),
                  'freshness_seconds': self.settings.health_ttl}
        if hasattr(self.adapter, 'connected'):
            result['worker_connected'] = self.adapter.connected
        return result

    async def ask(self, prompt, *, deadline=None, total_deadline=None, require_working=False, attachments=(),
                  required_capabilities=()):
        if self.pending >= self.settings.max_pending + 1:
            raise GatewayError('queue_full', 'Provider queue full', 429, submission='not_submitted')
        self.pending += 1
        self.notify()
        acquired = False
        try:
            wait = self.settings.queue_timeout if deadline is None else min(self.settings.queue_timeout, deadline - asyncio.get_running_loop().time())
            if wait <= 0:
                raise GatewayError('queue_timeout', 'Request expired before submission', submission='not_submitted')
            try:
                async with asyncio.timeout(wait):
                    await self.lock.acquire()
                    acquired = True
            except TimeoutError:
                raise GatewayError('queue_timeout', 'Request expired before submission', submission='not_submitted') from None
            if self.state in PAUSED:
                raise GatewayError('provider_paused', 'Provider paused; inspect and restart gateway', submission='not_submitted')
            kinds = {kind for kind, _ in attachments}
            if (kinds | set(required_capabilities)) & self.limited_capabilities().keys():
                raise GatewayError('attachment_rate_limited', 'Attachment capability temporarily limited',
                                   429, submission='not_submitted')
            if require_working and not self.working():
                raise GatewayError('provider_unverified', 'Provider is not currently verified', submission='not_submitted')
            budget = max(
                self.settings.response_timeout + 90,
                getattr(self.adapter, 'timeout', 0),
            )
            if total_deadline is not None:
                budget = min(budget, total_deadline - asyncio.get_running_loop().time())
            if budget <= 0 or (deadline is not None and asyncio.get_running_loop().time() >= deadline):
                raise GatewayError('queue_timeout', 'Request expired before submission', submission='not_submitted')
            try:
                pending = self.adapter.ask(prompt, attachments=attachments) if attachments else self.adapter.ask(prompt)
                answer = await asyncio.wait_for(pending, budget)
            except GatewayError as exc:
                if exc.code == 'attachment_rate_limited' and exc.submission == 'not_submitted' and kinds:
                    # Preserve text readiness. A mixed batch does not identify
                    # which individual capability hit the quota.
                    if len(kinds) == 1:
                        self.attachment_limits[kinds.pop()] = time.time() + ATTACHMENT_COOLDOWN_SECONDS
                        self.persist()
                    exc.status = 429
                    raise
                self.state, self.last_error = exc.code.upper(), exc.code
                self.last_check = time.time()
                self.persist()
                raise
            except (TimeoutError, asyncio.CancelledError) as exc:
                self.state, self.last_error = 'SUBMISSION_UNKNOWN', 'submission_unknown'
                self.last_check = time.time()
                self.persist()
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise GatewayError('submission_unknown', 'Request deadline exceeded; inspect before retrying', 504) from None
            except Exception:
                self.state, self.last_error = 'SUBMISSION_UNKNOWN', 'submission_unknown'
                self.last_check = time.time()
                self.persist()
                raise GatewayError('submission_unknown', 'Unexpected failure; inspect before retrying', 502) from None
            self.state, self.last_error = 'READY', None
            self.last_success = self.last_check = time.time()
            self.completed += 1
            self.persist()
            return answer
        finally:
            if acquired:
                self.lock.release()
            self.pending -= 1
            self.notify()
