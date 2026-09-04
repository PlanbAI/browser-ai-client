"""Browser-based AI clients."""
from .attachments import Attachment, AttachmentCapabilities, AttachmentKind, infer_attachment_kind
from .chatgpt import ChatGPTClient
from .credentials import CredentialsStore, ProviderCredentials
from .deepseek import DeepSeekClient
from .exceptions import (
    AuthenticationRequiredError,
    BrowserAIError,
    CredentialsConfigError,
    ResponseTimeoutError,
    UploadError,
)
from .gemini import GeminiClient
from .failover import BrowserAIClient, FailoverChatClient
from .huggingchat import HuggingChatClient
from .kimi import KimiClient
from .perplexity import PerplexityClient
from .qwen import QwenClient

__all__ = [
    "AuthenticationRequiredError",
    "Attachment",
    "AttachmentCapabilities",
    "AttachmentKind",
    "BrowserAIClient",
    "BrowserAIError",
    "ChatGPTClient",
    "CredentialsConfigError",
    "CredentialsStore",
    "DeepSeekClient",
    "FailoverChatClient",
    "GeminiClient",
    "HuggingChatClient",
    "infer_attachment_kind",
    "KimiClient",
    "PerplexityClient",
    "ProviderCredentials",
    "QwenClient",
    "ResponseTimeoutError",
    "UploadError",
]
