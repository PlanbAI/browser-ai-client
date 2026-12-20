import asyncio
import json

import httpx
import pytest

from gateway.errors import GatewayError
from gateway.paid_api import OpenAIAPIAdapter
from gateway.settings import Settings


KEY = 'sk-test-not-real-000000000000000000000000000000000000'


def settings(tmp_path, *, daily_limit=1):
    return Settings(
        'x' * 32,
        openai_api_enabled=True,
        openai_api_key=KEY,
        openai_model='gpt-test',
        openai_daily_limit_usd=daily_limit,
        openai_input_usd_per_1m=1,
        openai_output_usd_per_1m=2,
        openai_max_output_tokens=100,
        openai_usage_path=tmp_path / 'usage.json',
    )


def test_openai_paid_adapter_uses_fixed_official_endpoint_and_daily_budget(tmp_path):
    async def run():
        requests = []

        async def handler(request):
            requests.append(request)
            return httpx.Response(200, json={
                'choices': [{'message': {'content': 'answer'}}],
                'usage': {'prompt_tokens': 10, 'completion_tokens': 20},
            })

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        adapter = OpenAIAPIAdapter(settings(tmp_path), client=client)
        assert await adapter.ask('prompt') == 'answer'
        request = requests[0]
        assert str(request.url) == OpenAIAPIAdapter.endpoint
        assert request.headers['authorization'] == 'Bearer ' + KEY
        payload = json.loads(request.content)
        assert payload['model'] == 'gpt-test'
        assert payload['max_tokens'] == 100
        saved = json.loads((tmp_path / 'usage.json').read_text())
        assert float(saved['used_usd']) == pytest.approx(0.00005)
        await client.aclose()

    asyncio.run(run())


def test_paid_budget_exceeded_before_any_http_request(tmp_path):
    async def run():
        calls = []

        async def handler(request):
            calls.append(request)
            return httpx.Response(200, json={})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        adapter = OpenAIAPIAdapter(settings(tmp_path, daily_limit=0.00001), client=client)
        with pytest.raises(GatewayError) as err:
            await adapter.ask('prompt')
        assert err.value.code == 'paid_api_budget_exceeded'
        assert err.value.submission == 'not_submitted'
        assert calls == []
        await client.aclose()

    asyncio.run(run())


def test_paid_api_timeout_is_unknown_and_keeps_budget_reservation(tmp_path):
    async def run():
        calls = []

        async def handler(request):
            calls.append(request)
            raise httpx.ReadError('test transport error')

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        adapter = OpenAIAPIAdapter(settings(tmp_path), client=client)
        with pytest.raises(GatewayError) as err:
            await adapter.ask('prompt')
        assert err.value.code == 'submission_unknown'
        assert err.value.submission == 'unknown'
        assert len(calls) == 1
        used = float(json.loads((tmp_path / 'usage.json').read_text())['used_usd'])
        assert used > 0
        await client.aclose()

    asyncio.run(run())


def test_paid_api_rejection_refunds_reservation_and_attachments_are_pre_rejected(tmp_path):
    async def run():
        calls = []

        async def handler(request):
            calls.append(request)
            return httpx.Response(401, json={'error': {'message': 'secret must not leak'}})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        adapter = OpenAIAPIAdapter(settings(tmp_path), client=client)
        with pytest.raises(GatewayError) as err:
            await adapter.ask('prompt')
        assert err.value.code == 'paid_api_rejected'
        assert err.value.submission == 'not_submitted'
        assert json.loads((tmp_path / 'usage.json').read_text())['used_usd'] == '0'
        with pytest.raises(GatewayError) as attachment_error:
            await adapter.ask('prompt', attachments=[('files', {'buffer': b'x'})])
        assert attachment_error.value.submission == 'not_submitted'
        assert len(calls) == 1
        await client.aclose()

    asyncio.run(run())


def test_paid_provider_is_opt_in_and_requires_explicit_price_and_spend_limit(monkeypatch):
    monkeypatch.setenv('GATEWAY_TOKEN', 'x' * 32)
    monkeypatch.setenv('OPENAI_API_ENABLED', '1')
    monkeypatch.setenv('OPENAI_API_KEY', KEY)
    monkeypatch.setenv('OPENAI_API_MODEL', 'gpt-test')
    monkeypatch.setenv('OPENAI_DAILY_LIMIT_USD', '1')
    monkeypatch.setenv('OPENAI_INPUT_USD_PER_1M', '1')
    monkeypatch.setenv('OPENAI_OUTPUT_USD_PER_1M', '0')
    with pytest.raises(RuntimeError, match='daily USD limit'):
        Settings.load()
