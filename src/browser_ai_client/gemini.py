"""Gemini browser provider."""
from .core import BrowserChatClient


class GeminiClient(BrowserChatClient):
    input_selectors = (
        'rich-textarea div[contenteditable="true"]',
        'div[contenteditable="true"][aria-label*="prompt" i]',
        'div[contenteditable="true"][aria-label*="Gemini" i]',
        'textarea[aria-label*="prompt" i]',
    )
    response_selectors = (
        'message-content.model-response-text',
        '[data-testid="model-response"]',
        'model-response .markdown',
        '[data-message-author-role="assistant"]',
    )
    file_input_selectors = ('input[type="file"]',)
    attachment_selectors = (
        'file-preview', '[data-testid*="attachment"]',
        '[class*="attachment-preview"]', '[class*="file-preview"]',
    )
    upload_button_selectors = (
        'button[aria-label*="Add files" i]', '[role="button"][aria-label*="Add files" i]',
        'button[aria-label*="Upload" i]', 'button[aria-label*="Attach" i]',
        '[role="button"][aria-label*="Upload" i]', '[role="button"][aria-label*="Attach" i]',
    )
    def __init__(self, **kwargs):
        super().__init__("Gemini", "https://gemini.google.com/app", **kwargs)
