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
    file_input: tuple[str, ...] = ('input[type="file"]',)
    capabilities: frozenset[str] = frozenset()


PROVIDERS = {
    'chatgpt': Provider(
        'https://chatgpt.com/',
        ('#prompt-textarea', 'textarea[name="prompt"]', 'div[contenteditable="true"][data-testid="textbox"]',
         'form[data-type="unified-composer"] div.ProseMirror[contenteditable="true"]',
         'form:has(#composer-plus-btn) div[contenteditable="true"][role="textbox"]'),
        ('[data-message-author-role="assistant"]', '[data-testid="conversation-turn-assistant"]',
         '[data-message-role="assistant"] [data-assistant-markdown-root]'),
        ('button[data-testid="stop-button"]', 'button[aria-label*="Stop" i]',
         'button[aria-label^="Остановить"]'),
        ('[data-testid^="conversation-turn-"]:has([data-message-author-role="assistant"]) '
         'button[data-testid="copy-turn-action-button"]',
         '[data-message-author-role="assistant"] button[aria-label*="Copy" i]',
         '[data-testid="conversation-turn-assistant"] button[aria-label*="Copy" i]',
         '[data-message-role="assistant"][data-message-complete] [data-assistant-message-actions] button[data-copy-message]'),
        ('button[data-testid="send-button"]', 'button[aria-label*="Send" i]',
         'button[aria-label*="Отправить" i]'),
        capabilities=frozenset({'images', 'files'}),
    ),
    'deepseek': Provider(
        'https://chat.deepseek.com/',
        ('textarea', '#chat-input[contenteditable="true"]', 'div[contenteditable="true"][role="textbox"]'),
        ('[data-testid="assistant-message"]', '.ds-markdown', '[data-message-author-role="assistant"]'),
        ('button[aria-label*="Stop" i]', '[role="button"][aria-label*="Stop" i]', 'button[title*="Stop" i]'),
        ('button[aria-label*="Copy" i]', '[role="button"][aria-label*="Copy" i]', 'button[title*="Copy" i]',
         '[data-virtual-list-item-key]:has(.ds-assistant-message-main-content) [role="button"]:has(.ds-cross-fade)'),
    ),
    'gemini': Provider(
        'https://gemini.google.com/app',
        ('rich-textarea div[contenteditable="true"]', 'div[contenteditable="true"][aria-label*="prompt" i]'),
        ('message-content.model-response-text', 'model-response .markdown', '[data-testid="model-response"]'),
        ('button[aria-label*="Stop" i]', 'button[title*="Stop" i]'),
        ('button[aria-label*="Copy" i]', 'button[aria-label*="Good response" i]'),
        ('button[aria-label*="Send message" i]', 'button[aria-label="Send"]'),
        capabilities=frozenset({'images', 'files'}),
    ),
    'perplexity': Provider(
        'https://www.perplexity.ai/',
        ('textarea[placeholder*="Ask anything" i]', 'textarea[placeholder*="Ask" i]',
         'div[contenteditable="true"][role="textbox"]', 'textarea'),
        ('[data-testid="answer"]', '[data-testid="thread-answer"]',
         '[data-message-author-role="assistant"]', '.prose'),
        ('button[aria-label*="Stop" i]', 'button[title*="Stop" i]'),
        ('button[aria-label*="Copy" i]', '[data-testid*="copy" i]', 'button[aria-label^="Копировать"]',
         'button[aria-label^="Скопировать"]'),
        ('button[aria-label*="Submit" i]', 'button[aria-label*="Send" i]',
         'button[aria-label="Отправить"]', 'button[aria-label="Отправить запрос"]', 'button[type="submit"]'),
        capabilities=frozenset({'images', 'files'}),
    ),
}
