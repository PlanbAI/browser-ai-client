"""Kimi browser provider."""

from .core import BrowserChatClient


class KimiClient(BrowserChatClient):
    """Client for Kimi at ``kimi.com``."""

    input_selectors = (
        'textarea[placeholder*="Kimi" i]',
        'textarea[placeholder*="问"]',
        'div[contenteditable="true"][role="textbox"]',
        'div[contenteditable="true"]',
    )
    response_selectors = (
        '[data-testid="assistant-message"]', '[data-role="assistant"]',
        '.markdown-body', '.message-content.assistant',
    )
    file_input_selectors = ('input[type="file"]',)
    upload_button_selectors = (
        'button[aria-label*="Upload" i]', 'button[aria-label*="Attach" i]',
        'button[aria-label*="上传"]', 'button[aria-label*="文件"]',
    )
    attachment_selectors = (
        '[data-testid*="attachment"]', '[data-testid*="file"]',
        '[class*="attachment-preview"]', '[class*="file-preview"]',
    )

    def __init__(self, **kwargs) -> None:
        super().__init__("Kimi", "https://kimi.com/", **kwargs)
