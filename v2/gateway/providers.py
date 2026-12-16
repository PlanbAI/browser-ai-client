"""Conservative UI selectors; must be checked against the live provider UI.
No network interception, stealth flags, password handling or challenge solving.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    url: str
    composer: tuple[str, ...]
    response: tuple[str, ...]
    stop: tuple[str, ...]
    done: tuple[str, ...]
    send: tuple[str, ...] = ()


PROVIDERS = {
    'deepseek': Provider(
        'https://chat.deepseek.com/',
        ('textarea', '#chat-input[contenteditable="true"]', 'div[contenteditable="true"][role="textbox"]'),
        ('[data-testid="assistant-message"]', '.ds-markdown', '[data-message-author-role="assistant"]'),
        ('button[aria-label*="Stop" i]', '[role="button"][aria-label*="Stop" i]', 'button[title*="Stop" i]'),
        ('button[aria-label*="Copy" i]', '[role="button"][aria-label*="Copy" i]', 'button[title*="Copy" i]'),
    ),
    'gemini': Provider(
        'https://gemini.google.com/app',
        ('rich-textarea div[contenteditable="true"]', 'div[contenteditable="true"][aria-label*="prompt" i]'),
        ('message-content.model-response-text', 'model-response .markdown', '[data-testid="model-response"]'),
        ('button[aria-label*="Stop" i]', 'button[title*="Stop" i]'),
        ('button[aria-label*="Copy" i]', 'button[aria-label*="Good response" i]'),
        ('button[aria-label*="Send message" i]', 'button[aria-label="Send"]'),
    ),
}
