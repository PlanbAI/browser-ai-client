"""Open manual Google OAuth for one supported browser-chat provider."""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from browser_ai_client import AuthenticationRequiredError, BrowserAIClient, BrowserAIError


async def run(args: argparse.Namespace) -> int:
    client = BrowserAIClient(
        [args.provider], headless=False, profile_dir=args.profile_dir,
        debug_dir=args.debug_dir,
    )
    try:
        url = await client.login_with_google()
        print(f"Google OAuth opened: {url}")
        print("Complete Google login in the visible browser window.")
        await client.wait_for_google_login(args.timeout)
        print(f"Login saved for: {client.current_provider}")
        return 0
    except AuthenticationRequiredError as error:
        print(f"Google OAuth is unavailable: {error}")
        return 2
    except BrowserAIError as error:
        print(f"Browser error: {error}")
        return 2
    finally:
        await client.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=BrowserAIClient.supported_providers(), required=True)
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--profile-dir", type=Path, default=Path(".browser_profiles"))
    parser.add_argument("--debug-dir", type=Path, default=Path("debug/google-login"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
