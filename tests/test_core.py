"""Offline behavioural tests; they do not start a browser or contact a provider."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

from browser_ai_client import (
    Attachment,
    AttachmentKind,
    BrowserAIError,
    BrowserAIClient,
    ChatGPTClient,
    CredentialsStore,
    DeepSeekClient,
    HuggingChatClient,
    KimiClient,
    PerplexityClient,
    QwenClient,
    ResponseTimeoutError,
    UploadError,
)
from browser_ai_client.core import BrowserChatClient
from browser_ai_client.attachments import infer_attachment_kind
from browser_ai_client.onboarding import DEFAULT_PROVIDERS, build_parser


class EmptyPage:
    url = "https://example.test/chat"

    async def evaluate(self, _expression):
        return 2

    async def query_selector(self, _selector):
        return None

    async def query_selector_all(self, _selector):
        return []

    async def wait_for_timeout(self, _milliseconds):
        return None


class StableResponseClient(BrowserChatClient):
    async def ensure_ready(self):
        return True

    async def _response_count(self):
        return 1

    async def _last_response(self):
        return "A short but complete answer."


class AskResponseClient(BrowserChatClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.response_count_calls = 0
        self.sent_prompt = None

    async def ensure_ready(self):
        return True

    async def _response_count(self):
        self.response_count_calls += 1
        return 0 if self.response_count_calls == 1 else 1

    async def _last_response(self):
        return "" if self.response_count_calls <= 1 else "Returned by the provider."

    async def send_message(self, prompt):
        self.sent_prompt = prompt
        return True


class AutoCloseAskResponseClient(AskResponseClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stop_calls = 0

    async def stop(self):
        self.stop_calls += 1


class TransientResponseClient(StableResponseClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.read_attempts = 0

    async def _last_response(self):
        self.read_attempts += 1
        if self.read_attempts == 1:
            raise RuntimeError("Execution context was destroyed")
        return await super()._last_response()


class TimeoutProvider(BrowserChatClient):
    def __init__(self):
        super().__init__("Timeout", "https://timeout.test")
        self.calls = 0
        self.stopped = False

    async def ask(self, prompt, *, files=None, timeout=None):
        self.calls += 1
        raise ResponseTimeoutError("simulated timeout")

    async def stop(self):
        self.stopped = True


class AnswerProvider(BrowserChatClient):
    def __init__(self):
        super().__init__("Answer", "https://answer.test")
        self.calls = 0

    async def ask(self, prompt, *, files=None, timeout=None):
        self.calls += 1
        return f"answer: {prompt}"


class BrowserChatClientTests(unittest.IsolatedAsyncioTestCase):
    def test_constructor_exposes_configuration(self):
        client = DeepSeekClient(profile_dir="my-profile", timeout=12, navigation_timeout=5)
        self.assertEqual(client.timeout, 12)
        self.assertEqual(client.navigation_timeout, 5)
        self.assertEqual(str(client.profile_dir), "my-profile")

    def test_onboarding_defaults_skip_kimi_and_accept_provider_subset(self):
        self.assertNotIn("kimi", DEFAULT_PROVIDERS)
        args = build_parser().parse_args(["--providers", "deepseek", "gemini", "--method", "manual"])
        self.assertEqual(args.providers, ["deepseek", "gemini"])
        self.assertEqual(args.method, "manual")

    def test_chatgpt_has_its_own_profile_and_login_detection(self):
        client = ChatGPTClient()
        self.assertEqual(client.profile_dir.name, "chatgpt")
        client.page = type("LoginPage", (), {"url": "https://auth.openai.com/log-in"})()
        self.assertTrue(client.is_login_page())

    def test_new_provider_defaults_are_isolated(self):
        providers = (
            (QwenClient, "qwen", "chat.qwen.ai"),
            (KimiClient, "kimi", "kimi.com"),
            (PerplexityClient, "perplexity", "perplexity.ai"),
            (HuggingChatClient, "huggingchat", "huggingface.co/chat"),
        )
        for client_type, profile_name, url_part in providers:
            client = client_type()
            self.assertEqual(client.profile_dir.name, profile_name)
            self.assertIn(url_part, client.url)
            self.assertTrue(client.input_selectors)
            self.assertTrue(client.response_selectors)

    def test_credentials_store_reads_environment_references(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            path.write_text(json.dumps({"providers": {
                "ChatGPT": {
                    "username_env": "BROWSER_AI_TEST_USERNAME",
                    "password_env": "BROWSER_AI_TEST_PASSWORD",
                },
            }}), encoding="utf-8")
            old_username = os.environ.get("BROWSER_AI_TEST_USERNAME")
            old_password = os.environ.get("BROWSER_AI_TEST_PASSWORD")
            os.environ["BROWSER_AI_TEST_USERNAME"] = "user@example.test"
            os.environ["BROWSER_AI_TEST_PASSWORD"] = "not-a-real-password"
            credentials = CredentialsStore(path).get("chatgpt")
            if old_username is None:
                del os.environ["BROWSER_AI_TEST_USERNAME"]
            else:
                os.environ["BROWSER_AI_TEST_USERNAME"] = old_username
            if old_password is None:
                del os.environ["BROWSER_AI_TEST_PASSWORD"]
            else:
                os.environ["BROWSER_AI_TEST_PASSWORD"] = old_password
            self.assertEqual(credentials.username, "user@example.test")
            self.assertEqual(credentials.password, "not-a-real-password")
            self.assertNotIn("not-a-real-password", repr(credentials))

    def test_router_exposes_supported_and_configured_providers(self):
        router = BrowserAIClient(["qwen", "kimi"])
        self.assertIn("qwen", router.supported_providers())
        self.assertEqual(router.available_providers, ("qwen", "kimi"))
        router.select_provider("kimi")
        self.assertEqual(router.current_provider, "kimi")

    async def test_router_falls_back_only_after_response_timeout(self):
        timed_out = TimeoutProvider()
        answering = AnswerProvider()
        router = BrowserAIClient([timed_out, answering])
        self.assertEqual(await router.ask("hello"), "answer: hello")
        self.assertEqual(timed_out.calls, 1)
        self.assertTrue(timed_out.stopped)
        self.assertEqual(answering.calls, 1)
        self.assertEqual(router.current_provider, "answer")

    def test_validate_paths_rejects_missing_files(self):
        with self.assertRaises(UploadError):
            BrowserChatClient._validate_paths(["definitely-not-a-file.txt"])

    def test_attachment_type_inference_and_input_scoring(self):
        audio = Attachment("voice-note.m4a", AttachmentKind.AUDIO)
        document = Attachment("manual.pdf", AttachmentKind.DOCUMENT)
        self.assertEqual(infer_attachment_kind("voice-note.m4a"), AttachmentKind.AUDIO)
        self.assertGreater(BrowserChatClient._accept_score("audio/*,.pdf", [audio]), 0)
        self.assertGreater(BrowserChatClient._accept_score("application/pdf", [document]), 0)
        self.assertLess(BrowserChatClient._accept_score("image/*", [audio]), 0)

    async def test_empty_prompt_is_rejected_before_browser_work(self):
        with self.assertRaises(ValueError):
            await DeepSeekClient().ask("   ")

    async def test_google_login_requires_a_visible_browser(self):
        with self.assertRaises(BrowserAIError):
            await DeepSeekClient(headless=True).login_with_google()

    async def test_google_login_accepts_an_already_open_google_page(self):
        client = DeepSeekClient()
        client.page = type("GooglePage", (), {"url": "https://accounts.google.com/v3/signin"})()
        self.assertEqual(await client.login_with_google(), client.page.url)

    async def test_login_without_credentials_keeps_manual_fallback_open(self):
        client = DeepSeekClient()
        client.page = EmptyPage()
        self.assertFalse(await client.login())
        self.assertIsNone(client.last_login_error)

    async def test_failed_credential_login_is_explicit_and_non_throwing(self):
        client = DeepSeekClient()
        client.page = EmptyPage()
        self.assertFalse(await client.login("user@example.test", "not-a-real-password", timeout=0.001))
        self.assertIsInstance(client.last_login_error, BrowserAIError)

    async def test_password_login_requires_a_visible_browser(self):
        with self.assertRaises(BrowserAIError):
            await DeepSeekClient(headless=True).login("user", "password")

    async def test_missing_composer_is_an_explicit_error(self):
        client = BrowserChatClient("Test", "https://example.test")
        client.page = EmptyPage()
        client.ready = True
        with self.assertRaises(BrowserAIError):
            await client.send_message("hello")

    async def test_wait_returns_a_stable_new_response(self):
        client = StableResponseClient("Test", "https://example.test")
        client.page = EmptyPage()
        self.assertEqual(
            await client.wait_for_response(timeout=1, baseline_count=0, baseline_text=""),
            "A short but complete answer.",
        )

    async def test_ask_returns_provider_text(self):
        client = AskResponseClient("Test", "https://example.test", reuse_chat=False)
        client.page = EmptyPage()
        answer = await client.ask("Return this answer")
        self.assertEqual(answer, "Returned by the provider.")
        self.assertEqual(client.sent_prompt, "Return this answer")

    async def test_keep_browser_open_false_stops_after_ask(self):
        client = AutoCloseAskResponseClient(
            "Test", "https://example.test", keep_browser_open=False, reuse_chat=False
        )
        client.page = EmptyPage()
        await client.ask("Return this answer")
        self.assertEqual(client.stop_calls, 1)

    def test_reusable_chat_url_is_saved_per_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            profile_dir = Path(directory)
            client = BrowserChatClient("DeepSeek", "https://chat.deepseek.com/", profile_dir=profile_dir)
            client.page = type("ChatPage", (), {"url": "https://chat.deepseek.com/a/chat-id"})()
            client._remember_chat_url()
            restored = BrowserChatClient("DeepSeek", "https://chat.deepseek.com/", profile_dir=profile_dir)
            self.assertEqual(restored.current_chat_url, "https://chat.deepseek.com/a/chat-id")
            restored.reuse_chat = False
            self.assertIsNone(restored.current_chat_url)

    async def test_wait_retries_after_transient_navigation(self):
        client = TransientResponseClient("Test", "https://example.test")
        client.page = EmptyPage()
        self.assertEqual(
            await client.wait_for_response(timeout=2, baseline_count=0, baseline_text=""),
            "A short but complete answer.",
        )
        self.assertGreater(client.read_attempts, 1)

    async def test_response_timeout_is_explicit(self):
        client = BrowserChatClient("Test", "https://example.test")
        client.page = EmptyPage()
        client.ready = True
        with self.assertRaises(ResponseTimeoutError):
            await client.wait_for_response(timeout=0.001)
