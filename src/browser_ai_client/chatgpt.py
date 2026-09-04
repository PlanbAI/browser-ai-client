"""ChatGPT browser provider."""

from __future__ import annotations

from .core import BrowserChatClient


class ChatGPTClient(BrowserChatClient):
    """Client for the ChatGPT web interface at ``chatgpt.com``."""

    input_selectors = (
        '#prompt-textarea',
        'textarea.wm-composer-textarea',
        'textarea[name="prompt"]',
        'textarea[aria-label*="ChatGPT" i]',
        'div[contenteditable="true"][data-testid="textbox"]',
        'div[contenteditable="true"][role="textbox"]',
    )
    response_selectors = (
        '[data-message-author-role="assistant"]',
        '[data-testid="conversation-turn-assistant"]',
        'div[class*="messageCopy"]',
        'li[class*="messageTurn"]',
        'article [data-testid*="markdown"]',
    )
    file_input_selectors = ('input[type="file"]',)
    attachment_selectors = (
        '[data-testid*="file-upload"]',
        '[data-testid*="attachment"]',
        '[class*="attachment-preview"]',
        '[class*="file-preview"]',
    )
    upload_button_selectors = (
        '[data-testid="composer-plus-button"]',
        'button[aria-label*="Attach" i]',
        'button[aria-label*="Add photos" i]',
        'button[aria-label*="Upload" i]',
    )

    def __init__(self, **kwargs) -> None:
        super().__init__("ChatGPT", "https://chatgpt.com/", **kwargs)

    def is_login_page(self) -> bool:
        url = (self.page.url if self.page else "").lower()
        return super().is_login_page() or any(part in url for part in (
            "auth.openai.com", "chatgpt.com/auth", "openai.com/login",
        ))

    async def ensure_ready(self) -> bool:
        """Dismiss ChatGPT's cookie dialog before interacting with its composer."""
        ready = await super().ensure_ready()
        for selector in (
            'button:has-text("Принять все")', 'button:has-text("Accept all")',
            'button:has-text("Сохранять только обязательные")',
            'button:has-text("Reject non-essential")',
        ):
            button = await self.page.query_selector(selector)
            if button and await button.is_visible():
                await button.click()
                await self.page.wait_for_timeout(250)
                self.logger.debug("Dismissed ChatGPT cookie dialog")
                break
        return ready
