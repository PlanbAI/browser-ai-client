"""Opt-in official OpenAI API adapter with a persisted daily USD ceiling."""
import asyncio
import json
import os
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx

from .errors import GatewayError


class OpenAIAPIAdapter:
    endpoint = 'https://api.openai.com/v1/chat/completions'
    capabilities = frozenset()
    health_probe_enabled = False

    def __init__(self, settings, client=None):
        self.settings = settings
        self.timeout = settings.openai_timeout
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=15),
            follow_redirects=False,
            trust_env=False,
        )
        self._owns_client = client is None
        self._budget_lock = asyncio.Lock()

    def _cost(self, input_tokens, output_tokens):
        input_rate = Decimal(str(self.settings.openai_input_usd_per_1m))
        output_rate = Decimal(str(self.settings.openai_output_usd_per_1m))
        return (Decimal(input_tokens) * input_rate + Decimal(output_tokens) * output_rate) / Decimal(1_000_000)

    def _load_used(self, day):
        try:
            data = json.loads(self.settings.openai_usage_path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return Decimal('0')
        except OSError:
            raise
        except ValueError:
            raise OSError('Paid API budget store is invalid') from None
        if not isinstance(data, dict):
            raise OSError('Paid API budget store is invalid')
        if data.get('date') != day:
            return Decimal('0')
        try:
            used = Decimal(str(data['used_usd']))
        except (KeyError, ArithmeticError, ValueError):
            raise OSError('Paid API budget store is invalid') from None
        if not used.is_finite() or used < 0:
            raise OSError('Paid API budget store is invalid')
        return used

    def _save_used(self, day, used):
        path = self.settings.openai_usage_path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(prefix='.openai-usage-', dir=path.parent)
        try:
            if hasattr(os, 'fchmod'):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump({'date': day, 'used_usd': str(used)}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    async def _reserve(self, amount):
        async with self._budget_lock:
            day = datetime.now(timezone.utc).date().isoformat()
            used = self._load_used(day)
            limit = Decimal(str(self.settings.openai_daily_limit_usd))
            if used + amount > limit:
                raise GatewayError('paid_api_budget_exceeded',
                                   'Configured daily paid-API budget would be exceeded',
                                   429, submission='not_submitted')
            self._save_used(day, used + amount)
            return day

    async def _settle(self, day, reserved, actual):
        async with self._budget_lock:
            current_day = datetime.now(timezone.utc).date().isoformat()
            if current_day != day:
                return
            used = self._load_used(day)
            self._save_used(day, max(Decimal('0'), used - reserved + actual))

    async def ask(self, prompt, attachments=()):
        if attachments:
            raise GatewayError('unsupported_capability',
                               'Configured paid API is text-only', 400,
                               submission='not_submitted')
        # Byte length is a conservative upper bound for common byte-level
        # tokenizers; reserve the maximum completion before sending any bytes.
        input_bound = max(1, len(prompt.encode('utf-8'))) * 2 + 1024
        reserved = self._cost(input_bound, self.settings.openai_max_output_tokens)
        try:
            day = await self._reserve(reserved)
        except GatewayError:
            raise
        except OSError:
            raise GatewayError('paid_api_budget_unavailable',
                               'Paid API budget store is unavailable', 503,
                               submission='not_submitted') from None
        try:
            response = await self._client.post(
                self.endpoint,
                headers={'Authorization': 'Bearer ' + self.settings.openai_api_key},
                json={
                    'model': self.settings.openai_model,
                    'messages': [{'role': 'user', 'content': prompt}],
                    'max_tokens': self.settings.openai_max_output_tokens,
                },
            )
        except (httpx.TimeoutException, httpx.TransportError):
            # Keep the full reservation and stop: remote acceptance is unknown.
            raise GatewayError('submission_unknown',
                               'Paid API transport failed; inspect before retrying', 502) from None

        if response.status_code >= 400:
            if response.status_code < 500 and response.status_code != 408:
                await self._settle(day, reserved, Decimal('0'))
                code = 'rate_limited' if response.status_code == 429 else 'paid_api_rejected'
                raise GatewayError(code, 'Paid API rejected the request',
                                   response.status_code, submission='not_submitted')
            raise GatewayError('submission_unknown',
                               'Paid API returned a server error; inspect before retrying',
                               502)
        try:
            body = response.json()
            answer = body['choices'][0]['message']['content']
            if not isinstance(answer, str) or not answer:
                raise ValueError
        except (KeyError, IndexError, TypeError, ValueError):
            raise GatewayError('submission_unknown',
                               'Paid API response was incomplete; inspect before retrying',
                               502) from None

        try:
            usage = body.get('usage', {})
            input_tokens = int(usage['prompt_tokens'])
            output_tokens = int(usage['completion_tokens'])
            actual = self._cost(input_tokens, output_tokens)
        except (KeyError, TypeError, ValueError):
            actual = reserved
        await self._settle(day, reserved, actual)
        return answer

    async def close(self):
        if self._owns_client:
            await self._client.aclose()
