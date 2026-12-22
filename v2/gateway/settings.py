from dataclasses import dataclass
import math
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    token: str
    providers: tuple[str, ...] = ()
    profile_root: Path = Path('/data/profiles')
    response_timeout: float = 600
    queue_timeout: float = 60
    max_pending: int = 4
    max_prompt_chars: int = 32000
    sandbox: bool = False
    health_ttl: float = 86400
    default_strategy: str = 'first_available'
    default_order: tuple[str, ...] = ()
    fallback_order: tuple[str, ...] = ()
    browser_channel: str = ''
    status_path: Path | None = None
    enable_manual_fallback: bool = False
    manual_timeout: float = 240
    manual_operator_token: str = ''
    enable_health_probes: bool = False
    health_probe_interval: float = 86400
    windows_worker_token: str = ''
    windows_worker_providers: tuple[str, ...] = ()
    windows_worker_timeout: float = 720
    openai_api_enabled: bool = False
    openai_api_key: str = ''
    openai_model: str = 'gpt-4.1-mini'
    openai_daily_limit_usd: float = 0
    openai_input_usd_per_1m: float = 0
    openai_output_usd_per_1m: float = 0
    openai_max_output_tokens: int = 1024
    openai_timeout: float = 120
    openai_usage_path: Path = Path('/data/openai-usage.json')
    perplexity_images_enabled: bool = False

    @classmethod
    def load(cls):
        token = os.environ.get('GATEWAY_TOKEN', '')
        if len(token) < 32:
            raise RuntimeError('GATEWAY_TOKEN must be at least 32 characters')
        providers = tuple(dict.fromkeys(x.strip() for x in os.getenv('ENABLED_WEB_PROVIDERS', '').split(',') if x.strip()))
        config = cls(token=token, providers=providers,
                     perplexity_images_enabled=os.getenv('PERPLEXITY_IMAGES_ENABLED', '0') == '1',
                     profile_root=Path(os.getenv('PROFILE_ROOT', '/data/profiles')),
                      response_timeout=float(os.getenv('RESPONSE_TIMEOUT', '600')),
                     queue_timeout=float(os.getenv('QUEUE_TIMEOUT', '60')),
                     max_pending=int(os.getenv('MAX_PENDING', '4')),
                     max_prompt_chars=int(os.getenv('MAX_PROMPT_CHARS', '32000')),
                     sandbox=os.getenv('CHROMIUM_SANDBOX', '0') == '1',
                     health_ttl=float(os.getenv('HEALTH_TTL', '86400')),
                     default_strategy=os.getenv('DEFAULT_STRATEGY', 'first_available'),
                     default_order=tuple(x.strip() for x in os.getenv('DEFAULT_ORDER', '').split(',') if x.strip()),
                     fallback_order=tuple(x.strip() for x in os.getenv('FALLBACK_ORDER', '').split(',') if x.strip()),
                     browser_channel=os.getenv('BROWSER_CHANNEL', ''),
                     status_path=Path(os.getenv('STATUS_PATH', '/data/provider-status.json')),
                     enable_manual_fallback=os.getenv('ENABLE_MANUAL_FALLBACK', '0') == '1',
                     manual_timeout=float(os.getenv('MANUAL_TIMEOUT', '240')),
                     manual_operator_token=os.getenv('MANUAL_OPERATOR_TOKEN', ''),
                     enable_health_probes=os.getenv('ENABLE_HEALTH_PROBES', '1') == '1',
                     health_probe_interval=float(os.getenv('HEALTH_PROBE_INTERVAL', '86400')),
                     windows_worker_token=os.getenv('WINDOWS_WORKER_TOKEN', ''),
                     windows_worker_providers=tuple(dict.fromkeys(
                         x.strip() for x in os.getenv('WINDOWS_WORKER_PROVIDERS', '').split(',')
                         if x.strip())),
                      windows_worker_timeout=float(os.getenv('WINDOWS_WORKER_TIMEOUT', '720')),
                     openai_api_enabled=os.getenv('OPENAI_API_ENABLED', '0') == '1',
                     openai_api_key=os.getenv('OPENAI_API_KEY', ''),
                     openai_model=os.getenv('OPENAI_API_MODEL', 'gpt-4.1-mini'),
                     openai_daily_limit_usd=float(os.getenv('OPENAI_DAILY_LIMIT_USD', '0')),
                     openai_input_usd_per_1m=float(os.getenv('OPENAI_INPUT_USD_PER_1M', '0')),
                     openai_output_usd_per_1m=float(os.getenv('OPENAI_OUTPUT_USD_PER_1M', '0')),
                     openai_max_output_tokens=int(os.getenv('OPENAI_MAX_OUTPUT_TOKENS', '1024')),
                     openai_timeout=float(os.getenv('OPENAI_API_TIMEOUT', '120')),
                     openai_usage_path=Path(os.getenv('OPENAI_USAGE_PATH', '/data/openai-usage.json')))
        if config.browser_channel not in {'', 'chrome'}:
            raise RuntimeError('Invalid browser channel')
        if not (1 <= config.max_pending <= 100 and 1 <= config.max_prompt_chars <= 1000000 and 1 <= config.response_timeout <= 1800 and 1 <= config.queue_timeout <= 1800 and 1 <= config.manual_timeout <= 86400):
            raise RuntimeError('Invalid gateway limits')
        if config.manual_operator_token and len(config.manual_operator_token) > 256:
            raise RuntimeError('Invalid manual operator token')
        if not 60 <= config.health_probe_interval <= 604800:
            raise RuntimeError('Invalid provider health probe interval')
        if not 1 <= config.windows_worker_timeout <= 1800:
            raise RuntimeError('Invalid Windows worker timeout')
        if config.windows_worker_providers and len(config.windows_worker_token) < 32:
            raise RuntimeError('WINDOWS_WORKER_TOKEN must be at least 32 characters when Windows providers are enabled')
        if config.openai_api_enabled and (
                len(config.openai_api_key) < 20 or not config.openai_model
                or config.openai_daily_limit_usd <= 0
                or config.openai_input_usd_per_1m <= 0
                or config.openai_output_usd_per_1m <= 0
                or not all(math.isfinite(value) for value in (
                    config.openai_daily_limit_usd, config.openai_input_usd_per_1m,
                    config.openai_output_usd_per_1m))
                or not 1 <= config.openai_max_output_tokens <= 128000
                or not 1 <= config.openai_timeout <= 600):
            raise RuntimeError(
                'Enabled OpenAI API requires key, model, daily USD limit, valid input/output rates and limits')
        if not 1 <= config.health_ttl <= 86400 or config.default_strategy not in {'first_available', 'priority'}:
            raise RuntimeError('Invalid routing settings')
        return config
