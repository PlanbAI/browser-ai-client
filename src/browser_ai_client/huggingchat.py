"""HuggingChat browser provider."""

from .core import BrowserChatClient


class HuggingChatClient(BrowserChatClient):
    """Client for Hugging Face's HuggingChat web interface."""

    input_selectors = (
        'textarea[placeholder*="Type a message" i]',
        'textarea[placeholder*="message" i]',
        'div[contenteditable="true"][role="textbox"]',
        'textarea',
    )
    response_selectors = (
        '[data-testid="assistant-message"]', '[data-role="assistant"]',
        '.prose', '.message-content.assistant',
    )
    file_input_selectors = ('input[type="file"]',)
    upload_button_selectors = (
        'button[aria-label*="Attach" i]', 'button[aria-label*="Upload" i]',
        'button[title*="Attach" i]',
    )
    attachment_selectors = (
        '[data-testid*="attachment"]', '[data-testid*="file"]',
        '[class*="attachment-preview"]', '[class*="file-preview"]',
    )

    def __init__(self, **kwargs) -> None:
        super().__init__("HuggingChat", "https://huggingface.co/chat/", **kwargs)

    async def ensure_ready(self) -> bool:
        """Dismiss HuggingChat's first-visit welcome dialog when it appears."""
        ready = await super().ensure_ready()
        for selector in (
            'button:has-text("Start chatting")',
            'button:has-text("Начать чат")',
        ):
            button = await self.page.query_selector(selector)
            if button and await button.is_visible():
                await button.click()
                await self.page.wait_for_timeout(400)
                self.logger.debug("Dismissed HuggingChat welcome dialog")
                break
        return ready
