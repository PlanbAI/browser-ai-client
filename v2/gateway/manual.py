"""Operator-mediated fallback queue for requests handled on a workstation."""
import asyncio
import time
import uuid

from .errors import GatewayError


class ManualAdapter:
    """Wait for an authenticated operator to copy a prompt to a browser AI."""

    capabilities = frozenset()

    def __init__(self, timeout: float = 900):
        self.timeout = timeout
        self._queue = asyncio.Queue()
        self._jobs = {}

    async def ask(self, prompt, attachments=()):
        if attachments:
            raise GatewayError(
                'unsupported_capability', 'Manual fallback does not accept attachments',
                400, submission='not_submitted',
            )
        job_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        job = {'id': job_id, 'prompt': prompt, 'created': time.time(),
               'future': future, 'claimed': False}
        self._jobs[job_id] = job
        await self._queue.put(job_id)
        try:
            try:
                return await asyncio.wait_for(future, self.timeout)
            except TimeoutError:
                raise GatewayError(
                    'manual_timeout', 'Operator did not complete manual fallback in time',
                    504, submission='unknown' if job['claimed'] else 'not_submitted',
                ) from None
        finally:
            self._jobs.pop(job_id, None)

    async def next_job(self):
        while True:
            try:
                job_id = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                return None
            job = self._jobs.get(job_id)
            if job and not job['future'].done():
                job['claimed'] = True
                return {'id': job_id, 'prompt': job['prompt'], 'created': job['created']}

    def complete(self, job_id, answer):
        job = self._jobs.get(job_id)
        if not job or job['future'].done():
            return False
        job['future'].set_result(answer)
        return True

    async def close(self):
        for job in self._jobs.values():
            if not job['future'].done():
                job['future'].set_exception(GatewayError(
                    'manual_unavailable', 'Manual fallback stopped',
                    submission='unknown' if job['claimed'] else 'not_submitted',
                ))
