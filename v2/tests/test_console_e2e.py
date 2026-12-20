"""Local browser E2E for the Test Console against deterministic fake adapters.

Only loopback HTTP and local Chromium are used; no real provider site is contacted.
"""
import asyncio
import base64
import json
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from playwright.async_api import async_playwright

from gateway.api import create_app
from gateway.errors import GatewayError
from gateway.manual import ManualAdapter
from gateway.settings import Settings

TOKEN = 'e' * 32
H = {'Authorization': 'Bearer ' + TOKEN}
A, B = 'deepseek-web', 'gemini-web'
XSS = '<img src=x onerror="window.__xss=1"><script>window.__xss=2</script>'


class ConsoleFake:
    def __init__(self, name, delay=0.0):
        self.name = name
        self.delay = delay
        self.calls = []
        self.gate = None
        self.started = asyncio.Event()

    async def ask(self, prompt):
        self.calls.append(prompt)
        if self.delay:
            await asyncio.sleep(self.delay)
        lower = prompt.strip().lower()
        if lower.startswith('hold'):
            self.started.set()
            if self.gate is not None:
                await self.gate.wait()
            return 'released'
        if lower.startswith('timeout'):
            raise GatewayError('response_timeout', 'Completion not confirmed', 504, submission='unknown')
        if lower.startswith('xss'):
            return XSS
        return self.name + ': ' + prompt

    async def close(self):
        pass


@asynccontextmanager
async def serve(app):
    config = uvicorn.Config(app, host='127.0.0.1', port=0, log_level='error', access_log=False)
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(300):
            if server.started:
                break
            await asyncio.sleep(0.01)
        assert server.started, 'Uvicorn did not start'
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f'http://127.0.0.1:{port}'
    finally:
        server.should_exit = True
        await task


async def chromium_launch(pw):
    exe = os.getenv('TEST_CHROMIUM') or shutil.which('chromium')
    if not exe and not Path(pw.chromium.executable_path).exists():
        pytest.skip('Chromium not installed')
    return await pw.chromium.launch(headless=True, executable_path=exe)


async def wait_text(page, selector, text, starts=False, timeout=5000):
    await page.wait_for_function(
        """({selector, text, starts}) => {
            const value = document.querySelector(selector)?.textContent || '';
            return starts ? value.startsWith(text) : value.includes(text);
        }""",
        arg={'selector': selector, 'text': text, 'starts': starts},
        timeout=timeout,
    )
    return await page.text_content(selector)


def test_manual_console_receives_request():
    async def run():
        manual = ManualAdapter(timeout=120)
        app = create_app(Settings(TOKEN, manual_timeout=120), {'manual': manual})
        async with serve(app) as base:
            async with async_playwright() as pw:
                browser = await chromium_launch(pw)
                try:
                    page = await browser.new_page()
                    page_errors = []
                    page.on('pageerror', lambda error: page_errors.append(str(error)))
                    await page.goto(base + '/test')
                    await page.fill('#token', TOKEN)
                    async with httpx.AsyncClient(base_url=base, headers=H, timeout=90) as client:
                        completion = asyncio.create_task(client.post('/v1/chat/completions', json={
                            'model': 'manual-web',
                            'messages': [{'role': 'user', 'content': 'queued prompt'}],
                        }))
                        for _ in range(500):
                            if manual._queue.qsize():
                                break
                            await asyncio.sleep(.01)
                        assert manual._queue.qsize() == 1
                        await page.click('#manualnext')
                        await page.wait_for_function(
                            "document.querySelector('#manualprompt').value === 'queued prompt'")
                        assert await page.input_value('#manualprompt') == 'queued prompt', (
                            await page.text_content('#manualstatus'), page_errors
                        )
                        await page.fill('#manualanswer', 'operator answer')
                        await page.click('#submitmanual')
                        await wait_text(page, '#manualstatus', 'Answer returned')
                        response = await completion
                        assert response.status_code == 200
                        assert response.json()['choices'][0]['message']['content'] == 'operator answer'
                finally:
                    await browser.close()
    asyncio.run(run())


def test_manual_console_downloads_queued_attachment():
    async def run():
        manual = ManualAdapter(timeout=120)
        app = create_app(Settings(TOKEN, manual_timeout=120,
                                  manual_operator_token='1111'), {'manual': manual})
        raw_file = b'%PDF-1.4 manual console file'
        async with serve(app) as base:
            async with async_playwright() as pw:
                browser = await chromium_launch(pw)
                try:
                    page = await browser.new_page()
                    await page.goto(base + '/test')
                    await page.fill('#manualtoken', '1111')
                    async with httpx.AsyncClient(base_url=base, headers=H, timeout=90) as client:
                        completion = asyncio.create_task(client.post('/v1/chat/completions', json={
                            'model': 'manual-web',
                            'messages': [{'role': 'user', 'content': [
                                {'type': 'text', 'text': 'read this'},
                                {'type': 'file', 'file': {
                                    'filename': 'operator-report.pdf',
                                    'mime_type': 'application/pdf',
                                    'data': base64.b64encode(raw_file).decode(),
                                }},
                            ]}],
                        }))
                        for _ in range(500):
                            if manual._queue.qsize():
                                break
                            await asyncio.sleep(.01)
                        assert manual._queue.qsize() == 1
                        await page.click('#manualnext')
                        await page.wait_for_function(
                            "document.querySelector('#manualattachments button')")
                        assert await page.locator('#manualattachments button').count() == 1
                        async with page.expect_download() as download_info:
                            await page.click('#manualattachments button')
                        download = await download_info.value
                        assert download.suggested_filename == 'operator-report.pdf'
                        assert Path(await download.path()).read_bytes() == raw_file
                        await page.fill('#manualanswer', 'file reviewed')
                        await page.click('#submitmanual')
                        await wait_text(page, '#manualstatus', 'Answer returned')
                        response = await completion
                        assert response.status_code == 200
                        assert response.json()['choices'][0]['message']['content'] == 'file reviewed'
                finally:
                    await browser.close()
    asyncio.run(run())


def test_test_console_browser_e2e():
    async def run():
        fakes = {'deepseek': ConsoleFake('deepseek'), 'gemini': ConsoleFake('gemini')}
        cfg = Settings(TOKEN, providers=('deepseek', 'gemini'), max_pending=1, queue_timeout=3, response_timeout=5)
        app = create_app(cfg, fakes)
        async with serve(app) as base:
            async with async_playwright() as pw:
                browser = await chromium_launch(pw)
                try:
                    page = await browser.new_page()
                    page_errors = []
                    page.on('pageerror', lambda exc: page_errors.append(str(exc)))
                    await page.goto(base + '/test')
                    assert await page.title() == 'AI Gateway Test Console'
                    assert TOKEN not in await page.content()
                    await page.evaluate("""() => {
                        window.__copied = null;
                        const stub = {writeText: async (text) => { window.__copied = text; }};
                        try { Object.defineProperty(navigator, 'clipboard', {configurable: true, value: stub}); }
                        catch { navigator.clipboard.writeText = stub.writeText; }
                    }""")

                    # Token masking can be toggled with the checkbox; nothing is persisted.
                    assert await page.get_attribute('#token', 'type') == 'password'
                    assert await page.is_checked('#showtoken') is False
                    await page.fill('#token', TOKEN)
                    await page.check('#showtoken')
                    assert await page.get_attribute('#token', 'type') == 'text'
                    assert await page.input_value('#token') == TOKEN
                    assert TOKEN not in await page.content()
                    await page.uncheck('#showtoken')
                    assert await page.get_attribute('#token', 'type') == 'password'

                    # Invalid token: errors are displayed, no catalog, no submission.
                    await page.fill('#token', 'wrong-token')
                    await page.click('#refresh')
                    status = await wait_text(page, '#status', 'Invalid bearer token')
                    assert 'Invalid bearer token' in status
                    assert await page.locator('#model option').count() == 0
                    assert (await page.text_content('#providers')).strip() == 'Unavailable'
                    assert fakes['deepseek'].calls == [] and fakes['gemini'].calls == []

                    # Valid token: read-only refresh shows unverified providers without probing.
                    await page.fill('#token', TOKEN)
                    await page.click('#refresh')
                    await wait_text(page, '#status', 'Catalog refreshed', starts=True)
                    options = await page.eval_on_selector_all('#model option', 'els => els.map(e => e.value)')
                    assert options == [A, B]
                    availability = await page.text_content('#availability')
                    assert 'Working:  | Free:  |' in availability
                    assert f'{A}: UNVERIFIED working=false free=false queue=0 last_error=none' in availability
                    assert fakes['deepseek'].calls == [] and fakes['gemini'].calls == []
                    assert TOKEN not in await page.content()
                    providers = json.loads(await page.text_content('#providers'))
                    assert providers[A]['status'] == 'UNVERIFIED'

                    # Routing controls sync.
                    assert await page.is_disabled('#order') and await page.is_disabled('#skip')
                    await page.select_option('#strategy', 'first_available')
                    assert await page.is_disabled('#model')
                    assert not await page.is_disabled('#order') and await page.is_disabled('#skip')
                    await page.select_option('#strategy', 'priority')
                    assert await page.is_disabled('#model')
                    assert not await page.is_disabled('#order') and not await page.is_disabled('#skip')
                    await page.select_option('#strategy', 'fallback')
                    assert not await page.is_disabled('#model')
                    assert not await page.is_disabled('#order') and not await page.is_disabled('#skip')
                    await page.select_option('#strategy', 'fixed')
                    assert not await page.is_disabled('#model')
                    assert await page.is_disabled('#order') and await page.is_disabled('#skip')

                    # Explicit fixed send through the public API validates the provider.
                    await page.select_option('#model', A)
                    await page.fill('#prompt', 'hello')
                    await page.click('#send')
                    summary = await wait_text(page, '#summary', 'HTTP 200')
                    assert ' s | ' in summary and ' bytes | ' in summary
                    assert f'{A} | ok | attempts: {A}:ok:completed' in summary
                    assert await page.text_content('#answer') == 'deepseek: hello'
                    request = json.loads(await page.text_content('#request'))
                    assert request['model'] == A and request['routing'] == {'strategy': 'fixed'}
                    response = json.loads(await page.text_content('#response'))
                    assert response['model'] == A
                    assert response['routing']['attempts'] == [
                        {'model': A, 'code': 'ok', 'submission': 'completed'}]
                    assert fakes['deepseek'].calls == ['hello']

                    # Copy response JSON and sanitized curl never include the real token.
                    await page.click('#copyresponse')
                    await page.wait_for_function("window.__copied && window.__copied.includes('choices')")
                    copied = await page.evaluate('window.__copied')
                    assert 'deepseek: hello' in copied and TOKEN not in copied
                    await page.click('#copycurl')
                    await page.wait_for_function("window.__copied && window.__copied.startsWith('curl ')")
                    curl = await page.evaluate('window.__copied')
                    assert 'YOUR_GATEWAY_TOKEN' in curl and TOKEN not in curl
                    assert '/v1/chat/completions' in curl and base in curl

                    # Refresh reflects working/free state from the same API.
                    await page.click('#refresh')
                    await wait_text(page, '#status', 'Catalog refreshed', starts=True)
                    availability = await page.text_content('#availability')
                    assert f'Working: {A} | Free: {A} |' in availability
                    assert f'{A}: READY working=true free=true queue=0 last_error=none' in availability
                    assert f'{B}: UNVERIFIED working=false free=false' in availability

                    # Validate second provider, then exercise priority and fallback routing controls.
                    await page.select_option('#model', B)
                    await page.fill('#prompt', 'second')
                    await page.click('#send')
                    await wait_text(page, '#summary', 'HTTP 200')
                    assert await page.text_content('#answer') == 'gemini: second'
                    await page.click('#refresh')
                    await wait_text(page, '#status', 'Catalog refreshed', starts=True)

                    await page.select_option('#strategy', 'priority')
                    await page.fill('#order', f'{B},{A}')
                    await page.fill('#prompt', 'priority prompt')
                    await page.click('#send')
                    await wait_text(page, '#summary', 'HTTP 200')
                    assert f'{B} | ok | attempts: {B}:ok:completed' in await page.text_content('#summary')
                    request = json.loads(await page.text_content('#request'))
                    assert request['model'] == 'auto'
                    assert request['routing'] == {'strategy': 'priority', 'order': [B, A], 'skip_busy': False}

                    await page.select_option('#strategy', 'fallback')
                    await page.select_option('#model', A)
                    await page.fill('#order', B)
                    await page.check('#skip')
                    await page.fill('#prompt', 'fallback prompt')
                    await page.click('#send')
                    await wait_text(page, '#summary', 'HTTP 200')
                    request = json.loads(await page.text_content('#request'))
                    assert request['model'] == A
                    assert request['routing'] == {'strategy': 'fallback', 'order': [B], 'skip_busy': True}

                    # Duplicate UI clicks while pending must submit only once.
                    await page.select_option('#strategy', 'fixed')
                    await page.select_option('#model', A)
                    await page.fill('#prompt', 'slow once')
                    await page.evaluate("""() => {
                        const button = document.getElementById('send');
                        button.click();
                        button.click();
                    }""")
                    await wait_text(page, '#summary', 'HTTP 200')
                    assert fakes['deepseek'].calls.count('slow once') == 1

                    # Malicious provider output is rendered as plain text.
                    await page.fill('#prompt', 'xss payload')
                    await page.click('#send')
                    await wait_text(page, '#summary', 'HTTP 200')
                    assert await page.text_content('#answer') == XSS
                    assert await page.text_content('#response')
                    assert await page.evaluate('window.__xss === undefined')
                    assert await page.locator('#answer img, #answer script, #response img, #response script').count() == 0

                    # Invalid model error is shown with typed diagnostics.
                    await page.evaluate("""() => {
                        const select = document.getElementById('model');
                        const option = document.createElement('option');
                        option.value = 'missing-model';
                        option.textContent = 'missing-model';
                        select.appendChild(option);
                        select.value = 'missing-model';
                    }""")
                    await page.fill('#prompt', 'invalid model')
                    await page.click('#send')
                    summary = await wait_text(page, '#summary', 'HTTP 404')
                    assert 'model_not_found' in summary and 'attempts: none' in summary
                    assert 'submission: not_submitted' in await page.text_content('#answer')
                    await page.select_option('#model', A)

                    # Queue full: fill active + pending slots through the same public API.
                    gate = asyncio.Event()
                    fakes['deepseek'].gate = gate
                    fakes['deepseek'].started = asyncio.Event()
                    async with httpx.AsyncClient(base_url=base, headers=H, timeout=10) as client:
                        async def hold(prompt):
                            return await client.post('/v1/chat/completions', json={
                                'model': A, 'messages': [{'role': 'user', 'content': prompt}]})
                        first = asyncio.create_task(hold('hold active'))
                        second = asyncio.create_task(hold('hold queued'))
                        await asyncio.wait_for(fakes['deepseek'].started.wait(), 5)
                        for _ in range(100):
                            states = (await client.get('/providers')).json()
                            if states[A]['queue_size'] == 1:
                                break
                            await asyncio.sleep(0.02)
                        else:
                            pytest.fail('Queued request was not counted')
                        await page.fill('#prompt', 'queue full check')
                        await page.click('#send')
                        summary = await wait_text(page, '#summary', 'HTTP 429')
                        assert 'queue_full' in summary
                        assert 'submission: not_submitted' in await page.text_content('#answer')
                        gate.set()
                        responses = await asyncio.gather(first, second)
                        assert [r.status_code for r in responses] == [200, 200]
                        assert 'queue full check' not in fakes['deepseek'].calls
                    fakes['deepseek'].gate = None

                    # Timeout is reported as unknown submission and never retried by the console.
                    await page.select_option('#strategy', 'fixed')
                    await page.select_option('#model', A)
                    await page.fill('#prompt', 'timeout check')
                    before = fakes['deepseek'].calls.count('timeout check')
                    await page.click('#send')
                    summary = await wait_text(page, '#summary', 'HTTP 504')
                    assert 'response_timeout' in summary and f'attempts: {A}:response_timeout:unknown' in summary
                    assert 'submission: unknown' in await page.text_content('#answer')
                    assert fakes['deepseek'].calls.count('timeout check') == before + 1
                    response = json.loads(await page.text_content('#response'))
                    assert response['error']['code'] == 'response_timeout'

                    # Refresh reflects paused provider state from the same API.
                    await page.click('#refresh')
                    await wait_text(page, '#status', 'Catalog refreshed', starts=True)
                    availability = await page.text_content('#availability')
                    assert f'Working: {B} | Free: {B} |' in availability
                    assert f'{A}: RESPONSE_TIMEOUT working=false free=false' in availability
                    assert TOKEN not in await page.content()
                    assert page_errors == []
                finally:
                    await browser.close()

        # Empty provider catalog is also handled by the console.
        empty_app = create_app(Settings(TOKEN, providers=()), {})
        async with serve(empty_app) as base:
            async with async_playwright() as pw:
                browser = await chromium_launch(pw)
                try:
                    page = await browser.new_page()
                    await page.goto(base + '/test')
                    await page.fill('#token', TOKEN)
                    await page.click('#refresh')
                    await wait_text(page, '#status', 'No enabled providers', starts=True)
                    assert await page.locator('#model option').count() == 0
                    providers = json.loads(await page.text_content('#providers'))
                    assert providers[A]['status'] == 'DISABLED'
                    assert providers['perplexity-web']['status'] == 'DISABLED'
                    assert providers['chatgpt-web']['status'] == 'DISABLED'
                    availability = await page.text_content('#availability')
                    assert 'Working:  | Free:  |' in availability
                    assert TOKEN not in await page.content()
                finally:
                    await browser.close()

    asyncio.run(run())

