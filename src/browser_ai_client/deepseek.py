"""DeepSeek browser provider."""
from .core import BrowserChatClient


class DeepSeekClient(BrowserChatClient):
    username_selectors = (
        'input[placeholder*="Номер телефона"]',
        'input[placeholder*="электронной почты"]',
        'input[type="email"]', 'input[type="tel"]', 'input[autocomplete="username"]',
    )
    password_selectors = ('input[type="password"]',)
    input_selectors = (
        'textarea[placeholder*="DeepSeek" i]',
        'textarea',
        'textarea[placeholder*="Message"]', 'textarea[placeholder*="消息"]',
        '#chat-input[contenteditable="true"]', '.ds-editor [contenteditable="true"]',
        'div[contenteditable="true"][role="textbox"]',
    )
    response_selectors = (
        '[data-testid="assistant-message"]', '.ds-markdown',
        '[data-message-author-role="assistant"]',
    )
    file_input_selectors = ('input[type="file"][accept]', 'input[type="file"]')
    attachment_selectors = (
        '[data-testid*="file-preview"]', '.file-preview', '.upload-file-item',
        '[class*="file"] [class*="preview"]',
    )
    def __init__(self, **kwargs):
        super().__init__("DeepSeek", "https://chat.deepseek.com/", **kwargs)

    async def upload_attachments(self, attachments) -> bool:
        """DeepSeek accepts attachments one by one before recognition mode."""
        await self.ensure_ready()
        normalized = self._validate_attachments(attachments)
        for attachment in normalized:
            path = attachment.path
            file_input = await self._find_visible_file_input([attachment])
            if not file_input:
                from .exceptions import UploadError
                await self._raise_with_debug(UploadError("DeepSeek upload input was not found"))
            before = await self._attachment_count()
            try:
                await file_input.set_input_files([path])
            except Exception as exc:
                from .exceptions import UploadError
                await self._raise_with_debug(UploadError(f"DeepSeek rejected {path}: {exc}"))
            await self._verify_upload(file_input, [path], before)
        await self._enable_recognition_mode()
        self.logger.info("Uploaded %d file(s) to DeepSeek", len(normalized))
        return True

    async def _enable_recognition_mode(self):
        selectors = (
            'button:has-text("Отправить в режим распознавания")',
            'button:has-text("Send to recognition mode")',
            'a:has-text("Отправить в режим распознавания")',
            'a:has-text("Send to recognition mode")',
        )
        for _ in range(12):
            for selector in selectors:
                for element in await self.page.query_selector_all(selector):
                    if await element.is_visible():
                        await element.click(force=True)
                        await self.page.wait_for_timeout(1000)
                        self.logger.debug("Enabled DeepSeek recognition mode")
                        return
            await self.page.wait_for_timeout(500)
