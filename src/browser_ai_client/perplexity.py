"""Perplexity browser provider."""

from .core import BrowserChatClient


class PerplexityClient(BrowserChatClient):
    """Client for Perplexity at ``www.perplexity.ai``."""

    input_selectors = (
        'textarea[placeholder*="Ask anything" i]',
        'textarea[placeholder*="Ask" i]',
        'div[contenteditable="true"][role="textbox"]',
        'textarea',
    )
    response_selectors = (
        '[data-testid="answer"]', '[data-testid="thread-answer"]',
        '[data-message-author-role="assistant"]', '.prose',
    )
    file_input_selectors = ('input[type="file"]',)
    upload_button_selectors = (
        'button[aria-label*="Attach" i]', 'button[aria-label*="Upload" i]',
        'button[aria-label*="Add file" i]',
    )
    attachment_selectors = (
        '[data-testid*="attachment"]', '[data-testid*="file"]',
        '[class*="attachment-preview"]', '[class*="file-preview"]',
    )

    def __init__(self, **kwargs) -> None:
        super().__init__("Perplexity", "https://www.perplexity.ai/", **kwargs)
