from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    token: str
    providers: tuple[str, ...] = ()
    profile_root: Path = Path('/data/profiles')
    response_timeout: float = 180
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

    @classmethod
    def load(cls):
        token = os.environ.get('GATEWAY_TOKEN', '')
        if len(token) < 32:
            raise RuntimeError('GATEWAY_TOKEN must be at least 32 characters')
        providers = tuple(dict.fromkeys(x.strip() for x in os.getenv('ENABLED_WEB_PROVIDERS', '').split(',') if x.strip()))
        config = cls(token=token, providers=providers,
                     profile_root=Path(os.getenv('PROFILE_ROOT', '/data/profiles')),
                     response_timeout=float(os.getenv('RESPONSE_TIMEOUT', '180')),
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
                     health_probe_interval=float(os.getenv('HEALTH_PROBE_INTERVAL', '86400')))
        if config.browser_channel not in {'', 'chrome'}:
            raise RuntimeError('Invalid browser channel')
        if not (1 <= config.max_pending <= 100 and 1 <= config.max_prompt_chars <= 1000000 and 1 <= config.response_timeout <= 1800 and 1 <= config.queue_timeout <= 1800 and 1 <= config.manual_timeout <= 86400):
            raise RuntimeError('Invalid gateway limits')
        if config.manual_operator_token and len(config.manual_operator_token) > 256:
            raise RuntimeError('Invalid manual operator token')
        if not 60 <= config.health_probe_interval <= 604800:
            raise RuntimeError('Invalid provider health probe interval')
        if not 1 <= config.health_ttl <= 86400 or config.default_strategy not in {'first_available', 'priority'}:
            raise RuntimeError('Invalid routing settings')
        return config
