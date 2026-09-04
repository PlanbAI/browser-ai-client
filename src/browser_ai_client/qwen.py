"""Qwen Chat browser provider."""

from .core import BrowserChatClient


class QwenClient(BrowserChatClient):
    """Client for Alibaba Qwen Chat at ``chat.qwen.ai``."""

    input_selectors = (
        '#chat-input[contenteditable="true"]',
        'textarea.message-input-textarea',
        'textarea[placeholder*="Qwen" i]',
        'textarea[placeholder*="Ask" i]',
        'textarea[placeholder*="消息"]',
        'div[contenteditable="true"][role="textbox"]',
        'div[contenteditable="true"]',
    )
    response_selectors = (
        '[data-testid="assistant-message"]',
        '[data-role="assistant"]',
        '.message-content.assistant',
        '.markdown-body',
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
        super().__init__("Qwen", "https://chat.qwen.ai/", **kwargs)
