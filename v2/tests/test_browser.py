"""Offline DOM tests, using a local Chromium and synthetic HTML without network access."""
import asyncio
import os
import shutil
from pathlib import Path
import pytest
from playwright.async_api import async_playwright
from gateway.browser import (
    BrowserAdapter, SharedChromeSession, wait_response, check_page,
    response_snapshot, upload_attachments,
)
from gateway.errors import GatewayError
from gateway.providers import Provider, PROVIDERS
from playwright.async_api import Error as PlaywrightError

P = Provider('https://fixture.invalid/', ('textarea',), ('.reply',), ('#stop',), ('#done',))

async def with_page(test, html):
    async with async_playwright() as pw:
        exe = os.getenv('TEST_CHROMIUM') or shutil.which('chromium')
        if not exe and not Path(pw.chromium.executable_path).exists():
            pytest.skip('Chromium not installed')
        browser = await pw.chromium.launch(headless=True, executable_path=exe)
        try:
            page = await browser.new_page()
            await page.set_content(html)
            class FixturePage:
                url = P.url
                def __getattr__(self, name):
                    return getattr(page, name)
            await test(FixturePage())
        finally:
            await browser.close()

def test_generation_marker():
    async def run(page):
        assert await wait_response(page, P, 9) == 'Complete answer'
    asyncio.run(with_page(run, '''<div class="reply">Partial</div><button id="stop">Stop</button>
      <script>setTimeout(()=>{document.querySelector('.reply').textContent='Complete answer';document.querySelector('#stop').remove()},1200)</script>'''))

def test_no_marker_no_success():
    async def run(page):
        with pytest.raises(GatewayError, match='Completion not confirmed'):
            await wait_response(page, P, 2)
    asyncio.run(with_page(run, '<div class="reply">Incomplete</div>'))

def test_preexisting_done_marker():
    async def run(page):
        with pytest.raises(GatewayError, match='Completion not confirmed'):
            await wait_response(page, P, 2, done_at_start=True)
    asyncio.run(with_page(run, '<div class="reply">Incomplete</div><button id="done">Copy</button>'))


def test_existing_conversation_waits_for_a_new_reply():
    async def run(page):
        answer = await wait_response(
            page, P, 9,
            baseline_replies=['Previous answer'],
            baseline_done_count=1,
        )
        assert answer == 'New answer'
    asyncio.run(with_page(run, '''<div class="reply">Previous answer</div><button id="done">Copy</button>
      <script>setTimeout(()=>{
        document.body.insertAdjacentHTML('beforeend',
          '<div class="reply">New answer</div><button id="done">Copy</button>');
      }, 1200)</script>'''))


def test_rate_limit():
    async def run(page):
        with pytest.raises(GatewayError) as err:
            await check_page(page, P)
        assert err.value.code == 'rate_limited'
    asyncio.run(with_page(run, '<div role="alert">Rate limit reached</div>'))

def test_hidden_responses_ignored():
    async def run(page):
        assert await response_snapshot(page, P.response) == ('.reply', ['visible'])
    asyncio.run(with_page(run, '<div class="reply">visible</div><div class="reply" hidden>hidden</div>'))

def test_deepseek_completion_action_appears_after_generation():
    async def run(page):
        page.url = PROVIDERS['deepseek'].url
        assert await wait_response(page, PROVIDERS['deepseek'], 9) == 'Complete answer'
    asyncio.run(with_page(run, '''<div data-virtual-list-item-key="1">
      <div class="ds-assistant-message-main-content ds-markdown">Partial</div></div>
      <script>setTimeout(()=>{
        const item = document.querySelector('[data-virtual-list-item-key]');
        item.querySelector('.ds-markdown').textContent = 'Complete answer';
        item.insertAdjacentHTML('beforeend', '<div role="button"><div class="ds-cross-fade">Copy</div></div>');
      }, 1200)</script>'''))

def test_deepseek_user_copy_is_not_completion():
    async def run(page):
        page.url = PROVIDERS['deepseek'].url
        with pytest.raises(GatewayError, match='Completion not confirmed'):
            await wait_response(page, PROVIDERS['deepseek'], 2)
    asyncio.run(with_page(run, '''<div data-virtual-list-item-key="1">
      <div role="button"><div class="ds-cross-fade">Copy</div></div></div>
      <div data-virtual-list-item-key="2">
      <div class="ds-assistant-message-main-content ds-markdown">Partial</div></div>'''))

def test_chatgpt_anonymous_completed_answer():
    async def run(page):
        page.url = PROVIDERS['chatgpt'].url
        assert await wait_response(page, PROVIDERS['chatgpt'], 9) == 'Complete answer'
    asyncio.run(with_page(run, '''<li data-message-role="assistant">
      <div data-assistant-markdown-root>Partial</div></li>
      <script>setTimeout(()=>{
        const item = document.querySelector('[data-message-role="assistant"]');
        item.querySelector('[data-assistant-markdown-root]').textContent = 'Complete answer';
        item.setAttribute('data-message-complete', '');
        item.insertAdjacentHTML('beforeend', '<div data-assistant-message-actions><button data-copy-message>Copy</button></div>');
      }, 1200)</script>'''))

def test_chatgpt_partial_answer_is_not_complete():
    async def run(page):
        page.url = PROVIDERS['chatgpt'].url
        with pytest.raises(GatewayError, match='Completion not confirmed'):
            await wait_response(page, PROVIDERS['chatgpt'], 2)
    asyncio.run(with_page(run, '''<li data-message-role="assistant">
      <div data-assistant-markdown-root>Partial</div>
      <div data-assistant-message-actions><button data-copy-message>Copy</button></div></li>'''))

def test_upload_uses_matching_inputs_and_keeps_multiple_files():
    async def run(page):
        provider = Provider('https://fixture.invalid/', ('textarea',), ('.reply',), ('#stop',), ('#done',))
        attachments = [
            ('images', {'filename':'first.png','mime_type':'image/png','buffer':b'png-one'}),
            {'filename':'second.jpg','mime_type':'image/jpeg','buffer':b'jpg-two'},
            ('files', {'filename':'report.pdf','mime_type':'application/pdf','buffer':b'pdf-three'}),
        ]
        await upload_attachments(page, provider, attachments)
        values = await page.locator('input[type="file"]').evaluate_all(
            '(xs) => xs.map(x => Array.from(x.files, f => f.name))')
        assert values == [['report.pdf'], ['first.png', 'second.jpg']]
    asyncio.run(with_page(run, '''<input type="file" accept=".pdf" multiple>
      <input type="file" accept="image/*" multiple>'''))

def test_upload_rejects_unaccepted_type_before_submission():
    async def run(page):
        provider = Provider('https://fixture.invalid/', ('textarea',), ('.reply',), ('#stop',), ('#done',))
        with pytest.raises(GatewayError) as err:
            await upload_attachments(page, provider, [
                {'filename':'script.exe','mime_type':'application/octet-stream','buffer':b'no'}])
        assert err.value.code == 'unsupported_attachment_type'
        assert err.value.submission == 'not_submitted'
    asyncio.run(with_page(run, '<input type="file" accept="image/*">'))


def test_shared_workstation_tab_stays_open_for_manual_recovery():
    class Page:
        url = PROVIDERS['deepseek'].url

        def __init__(self):
            self.closed = False

        async def goto(self, *args, **kwargs):
            raise PlaywrightError('fixture navigation failure')

        def is_closed(self):
            return self.closed

        async def close(self):
            self.closed = True

    class Context:
        def __init__(self):
            self.page = Page()

        async def new_page(self):
            return self.page

    async def run():
        adapter = BrowserAdapter(
            'deepseek', PROVIDERS['deepseek'], object(), shared_session=object())
        adapter.context = Context()
        with pytest.raises(GatewayError) as err:
            await adapter.ask('not submitted')
        assert err.value.code == 'browser_unavailable'
        assert err.value.submission == 'not_submitted'
        assert adapter.context.page.closed is False
        assert adapter.context is not None

    asyncio.run(run())


def test_extension_session_attaches_to_requested_profile_and_disconnects_cleanly(tmp_path, monkeypatch):
    class Context:
        closed = False

        def set_default_timeout(self, timeout):
            self.timeout = timeout

        async def close(self):
            self.closed = True

    class Browser:
        def __init__(self):
            self.contexts = [Context()]
            self.closed = False

        async def close(self):
            self.closed = True

    class Chromium:
        def __init__(self):
            self.browser = Browser()
            self.calls = []

        async def connect_over_cdp(self, endpoint, timeout):
            self.calls.append((endpoint, timeout))
            return self.browser

    class Playwright:
        def __init__(self):
            self.chromium = Chromium()
            self.stopped = False

        async def stop(self):
            self.stopped = True

    class Manager:
        def __init__(self):
            self.playwright = Playwright()

        async def start(self):
            return self.playwright

    manager = Manager()
    monkeypatch.setattr('gateway.browser.async_playwright', lambda: manager)

    async def run():
        session = SharedChromeSession(
            tmp_path, profile_directory='Profile 3', connection_mode='extension')
        await session.start()
        assert session.context is manager.playwright.chromium.browser.contexts[0]
        assert session.context.timeout == 10000
        assert manager.playwright.chromium.calls == [
            ('extension://chrome/Profile 3', 120000)]
        await session.close()
        assert manager.playwright.chromium.browser.closed is True
        assert manager.playwright.chromium.browser.contexts[0].closed is False
        assert manager.playwright.stopped is True

    asyncio.run(run())
