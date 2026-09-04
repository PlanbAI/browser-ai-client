"""Interactive, user-mediated setup of persistent browser profiles."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable, Sequence
from pathlib import Path

from .exceptions import BrowserAIError
from .failover import BrowserAIClient


DEFAULT_PROVIDERS = tuple(provider for provider in BrowserAIClient.supported_providers() if provider != "kimi")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Open each provider in a visible browser so its owner can complete "
            "Google OAuth or another supported login. No password is requested."
        )
    )
    parser.add_argument(
        "--providers", nargs="+", choices=BrowserAIClient.supported_providers(),
        default=DEFAULT_PROVIDERS,
        help="Ordered providers to set up (default: all except Kimi)",
    )
    parser.add_argument(
        "--profile-dir", type=Path, default=Path(".browser_profiles"),
        help="Root directory; a separate persistent profile is created per provider",
    )
    parser.add_argument(
        "--method", choices=("google", "manual", "password"), default="google",
        help="Login path: Google OAuth, any manual provider login, or credentials_file",
    )
    parser.add_argument(
        "--credentials-file", type=Path,
        help="Optional local JSON config used only with --method password",
    )
    parser.add_argument("--timeout", type=float, default=300.0, help="Manual-login wait time in seconds")
    return parser


async def setup_provider(
    provider: str,
    *,
    profile_dir: Path,
    method: str,
    credentials_file: Path | None,
    timeout: float,
    prompt: Callable[[str], str] = input,
) -> bool:
    """Set up one provider and return whether its session appears usable."""
    client = BrowserAIClient(
        [provider], headless=False, profile_dir=profile_dir,
        credentials_file=credentials_file,
    )
    try:
        await client.start()
        print(f"\n[{provider}] Browser opened with profile: {client.client.profile_dir}")
        if method == "password":
            if await client.login():
                return True
            print(f"[{provider}] Configured login was not confirmed: {client.client.last_login_error}")
            prompt("Complete login manually in the visible browser, then press Enter here... ")
            return await client.wait_for_manual_login(timeout)

        if method == "google":
            try:
                await client.login_with_google()
                print(f"[{provider}] Google OAuth opened in the visible browser.")
                prompt("Complete Google login, return to the provider, then press Enter here... ")
                return await client.wait_for_google_login(timeout)
            except BrowserAIError as error:
                print(f"[{provider}] Google OAuth could not be opened: {error}")
                print(f"[{provider}] Use the provider's visible login form instead.")

        prompt("Complete provider login manually in the visible browser, then press Enter here... ")
        return await client.wait_for_manual_login(timeout)
    except BrowserAIError as error:
        print(f"[{provider}] Setup was not confirmed: {error}")
        return False
    finally:
        await client.stop()


async def run_setup(args: argparse.Namespace, prompt: Callable[[str], str] = input) -> int:
    if args.timeout <= 0:
        raise ValueError("timeout must be positive")
    outcomes: dict[str, bool] = {}
    for provider in args.providers:
        outcomes[provider] = await setup_provider(
            provider,
            profile_dir=args.profile_dir,
            method=args.method,
            credentials_file=args.credentials_file,
            timeout=args.timeout,
            prompt=prompt,
        )
    print("\nProfile setup summary:")
    for provider, ready in outcomes.items():
        print(f"  {'OK' if ready else 'CHECK'}  {provider}")
    return 0 if all(outcomes.values()) else 2


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run_setup(args))
    except KeyboardInterrupt:
        print("\nSetup cancelled. Completed browser profiles remain saved.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
