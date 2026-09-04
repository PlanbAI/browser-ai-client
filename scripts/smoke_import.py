"""Offline smoke check: imports and constructs both public clients only."""

from __future__ import annotations

from browser_ai_client import (
    ChatGPTClient,
    BrowserAIClient,
    DeepSeekClient,
    GeminiClient,
    HuggingChatClient,
    KimiClient,
    PerplexityClient,
    QwenClient,
)


def main() -> None:
    assert BrowserAIClient.supported_providers()
    for client_type in (
        DeepSeekClient, GeminiClient, ChatGPTClient, QwenClient, KimiClient,
        PerplexityClient, HuggingChatClient,
    ):
        client = client_type(profile_dir=f".smoke-profiles/{client_type.__name__}")
        methods = (
            "start", "stop", "ensure_ready", "ask", "upload_files", "upload_attachments", "upload_audio",
            "upload_images", "upload_documents", "attachment_capabilities", "send_message", "wait_for_response",
            "login", "wait_for_manual_login", "login_with_google", "wait_for_google_login", "reset_chat",
        )
        assert all(callable(getattr(client, method)) for method in methods)
        print(f"OK: {client_type.__name__}")
    print("OK: BrowserAIClient")


if __name__ == "__main__":
    main()
