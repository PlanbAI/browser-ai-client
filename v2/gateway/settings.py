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
                     sandbox=os.getenv('CHROMIUM_SANDBOX', '0') == '1')
        if not (1 <= config.max_pending <= 100 and 1 <= config.max_prompt_chars <= 1000000 and 1 <= config.response_timeout <= 1800 and 1 <= config.queue_timeout <= 1800):
            raise RuntimeError('Invalid gateway limits')
        return config
