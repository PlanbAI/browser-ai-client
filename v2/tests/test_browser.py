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

def test_chatgpt_signed_in_turn_actions_outside_message():
    from gateway.browser import visible

    async def run(page):
        provider = PROVIDERS['chatgpt']
        page.url = provider.url
        composer = await visible(page, provider.composer)
        assert await composer.get_attribute('id') == 'composer'
        assert await visible(page, provider.done) is None
        await page.locator('section').last.evaluate('''turn => turn.insertAdjacentHTML(
            'beforeend', '<button data-testid="copy-turn-action-button">Копировать</button>')''')
        assert await wait_response(page, provider, 8, baseline_done_count=0) == 'Complete answer'

    asyncio.run(with_page(run, '''<div contenteditable="true" role="textbox">Unrelated</div>
      <form data-type="unified-composer"><div class="ProseMirror" id="composer" contenteditable="true"></div></form>
      <section data-testid="conversation-turn-1"><div data-message-author-role="user">Question</div>
        <button data-testid="copy-turn-action-button">Копировать</button></section>
      <section data-testid="conversation-turn-2"><div data-message-author-role="assistant">Complete answer</div></section>'''))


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


def test_chatgpt_send_selector_supports_russian_ui():
    assert 'button[aria-label*="Отправить" i]' in PROVIDERS['chatgpt'].send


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


def test_gemini_upload_accepts_preview_when_framework_clears_input():
    async def run(page):
        provider = Provider(
            'https://gemini.google.com/app', ('textarea',), ('.reply',),
            ('#stop',), ('#done',),
        )
        await upload_attachments(page, provider, [{
            'filename': 'image.png', 'mime_type': 'image/png', 'buffer': b'png-data',
        }])
        assert await page.locator('input[type="file"]').evaluate('(e) => e.files.length') == 0
        assert await page.locator('button[aria-label="Remove attachment"]').count() == 1

    asyncio.run(with_page(run, '''<input type="file" accept="image/*,video/*">
      <div id="preview"></div>
      <script>
        document.querySelector('input').addEventListener('change', e => {
          document.querySelector('#preview').insertAdjacentHTML(
            'beforeend', '<button aria-label="Remove attachment">Remove</button>');
          e.target.value = '';
        });
      </script>'''))


def test_chatgpt_upload_accepts_accessible_file_preview_when_input_clears():
    async def run(page):
        provider = Provider(
            'https://chatgpt.com/', ('textarea',), ('.reply',),
            ('#stop',), ('#done',),
        )
        await upload_attachments(page, provider, [{
            'filename': 'image.png', 'mime_type': 'image/png', 'buffer': b'png-data',
        }])
        assert await page.locator('input[type="file"]').evaluate('(e) => e.files.length') == 0
        assert await page.locator('form [aria-label*="image.png"]').count() == 2

    asyncio.run(with_page(run, '''<form>
      <input type="file" accept="image/*" multiple><div id="preview"></div>
      <script>
        document.querySelector('input').addEventListener('change', e => {
          document.querySelector('#preview').insertAdjacentHTML(
            'beforeend', '<button aria-label="image.png"></button>' +
              '<button aria-label="Delete file: image.png"></button>');
          e.target.value = '';
        });
      </script>
    </form>'''))


def test_perplexity_upload_accepts_renamed_accessible_preview_when_input_clears():
    async def run(page):
        provider = Provider(
            'https://www.perplexity.ai/', ('textarea',), ('.reply',),
            ('#stop',), ('#done',),
        )
        await upload_attachments(page, provider, [{
            'filename': 'quadrants.png', 'mime_type': 'image/png', 'buffer': b'png-data',
        }])
        assert await page.locator('input[type="file"]').evaluate('(e) => e.files.length') == 0
        assert await page.locator('button[aria-label^="Удалить "]').count() == 1

    asyncio.run(with_page(run, '''<input type="file" accept=".png,.jpg,.jpeg" multiple>
      <script>
        document.querySelector('input').addEventListener('change', e => {
          document.body.insertAdjacentHTML(
            'beforeend', '<button aria-label="Удалить quadrants.jpg">×</button>');
          e.target.value = '';
        });
      </script>'''))


def test_perplexity_document_limit_after_selection_is_not_an_upload_timeout():
    async def run(page):
        with pytest.raises(GatewayError) as err:
            await upload_attachments(page, PROVIDERS['perplexity'], [
                ('images', {'filename': 'image.png', 'mime_type': 'image/png', 'buffer': b'png'})])
        assert err.value.code == 'attachment_rate_limited'
        assert err.value.submission == 'not_submitted'
        assert not await page.locator('dialog').is_visible()

    asyncio.run(with_page(run, '''<p>Upgrade for more document analysis</p>
        <input type="file" accept=".png" onchange="this.value='';document.querySelector('dialog').showModal()">
        <dialog>Обновите для получения дополнительного анализа документов
          <button onclick="this.closest('dialog').close()">Закрыть</button></dialog>'''))


def test_restore_shared_tabs_reuses_group_and_recovers_closed_tabs_and_disconnect(tmp_path):
    from types import SimpleNamespace

    class Page:
        def __init__(self, url):
            self.url = url
            self.closed = False

        def is_closed(self):
            return self.closed

        async def goto(self, url, **kwargs):
            assert self.url == 'about:blank'
            self.url = url

    class Context:
        def __init__(self, pages):
            self.pages = pages

        async def new_page(self):
            page = Page('about:blank')
            self.pages.append(page)
            return page

    async def run():
        sites = {key: PROVIDERS[key] for key in ('perplexity', 'gemini')}
        session = SharedChromeSession(tmp_path, connection_mode='extension')
        original = Page('https://www.perplexity.ai/search/existing')
        session.context = Context([original])
        await session.restore_tabs(sites)
        assert session.context.pages[0] is original
        gemini = session.context.pages[1]
        assert gemini.url == sites['gemini'].url
        gemini.url = 'https://accounts.google.com/signin'
        await session.restore_tabs(sites)
        assert len(session.context.pages) == 2
        gemini.closed = True
        await session.restore_tabs(sites)
        assert len(session.context.pages) == 3
        assert session.context.pages[-1].url == sites['gemini'].url
        adapter = BrowserAdapter('gemini', sites['gemini'], object(), shared_session=session)
        await adapter.start()
        stale = adapter.context
        fresh = Context([Page('about:blank')])

        async def reconnect():
            if session.context is None:
                session.context = fresh

        async def disconnect():
            pass

        session.browser = SimpleNamespace(is_connected=lambda: False, close=disconnect)
        session.start = reconnect
        await session.restore_tabs(sites)
        await adapter.start()
        assert adapter.context is fresh and stale is not fresh
        assert [p.url for p in fresh.pages] == [site.url for site in sites.values()]

    asyncio.run(run())


def test_missing_extension_tab_does_not_create_another_tab():
    async def run():
        from types import SimpleNamespace
        adapter = BrowserAdapter('perplexity', PROVIDERS['perplexity'], object(),
                                 shared_session=SimpleNamespace(connection_mode='extension'))
        adapter.context = SimpleNamespace(pages=[])
        with pytest.raises(GatewayError) as err:
            await adapter.ask('not submitted')
        assert err.value.submission == 'not_submitted'
        assert err.value.code == 'ui_changed'

    asyncio.run(run())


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

        async def connect_over_cdp(self, endpoint, **options):
            self.calls.append((endpoint, options))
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
            ('extension://chrome/Profile 3', {'timeout': 120000})]
        await session.close()
        assert manager.playwright.chromium.browser.closed is True
        assert manager.playwright.chromium.browser.contexts[0].closed is False
        assert manager.playwright.stopped is True

    asyncio.run(run())


def test_extension_connection_uses_configured_auth_token(tmp_path, monkeypatch):
    class Context:
        def set_default_timeout(self, _):
            pass

    class Browser:
        contexts = [Context()]

        async def close(self):
            pass

    class Chromium:
        def __init__(self):
            self.options = None

        async def connect_over_cdp(self, endpoint, **options):
            self.endpoint, self.options = endpoint, options
            return Browser()

    class Playwright:
        def __init__(self):
            self.chromium = Chromium()

        async def stop(self):
            pass

    class Manager:
        def __init__(self):
            self.playwright = Playwright()

        async def start(self):
            return self.playwright

    manager = Manager()
    monkeypatch.setattr('gateway.browser.async_playwright', lambda: manager)
    monkeypatch.setenv('PLAYWRIGHT_MCP_EXTENSION_TOKEN', 'test-extension-secret')

    async def run():
        session = SharedChromeSession(
            tmp_path, profile_directory='Profile 3', connection_mode='extension')
        await session.start()
        assert manager.playwright.chromium.endpoint == 'extension://chrome/Profile 3'
        assert manager.playwright.chromium.options == {
            'timeout': 120000,
            'headers': {
                'x-playwright-extension-token': 'test-extension-secret',
                'x-playwright-extension-client-name': 'Browser AI Worker',
                'x-playwright-extension-tab-group-title': 'Browser AI Worker',
                'x-playwright-extension-resume-session': 'true',
            },
        }
        await session.close()

    asyncio.run(run())
