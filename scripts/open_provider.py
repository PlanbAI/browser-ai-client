"""Keep one provider's persistent browser window open for manual login."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from browser_ai_client import BrowserAIClient


async def run(provider: str, profile_dir: Path) -> None:
    client = BrowserAIClient([provider], headless=False, profile_dir=profile_dir)
    await client.start()
    print(f"{provider} is open. Complete manual login in the browser; press Ctrl+C here to close it.")
    try:
        await asyncio.Event().wait()
    finally:
        await client.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=BrowserAIClient.supported_providers(), required=True)
    parser.add_argument("--profile-dir", type=Path, default=Path(".browser_profiles"))
    args = parser.parse_args()
    try:
        asyncio.run(run(args.provider, args.profile_dir))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
