"""Send one real browser request through a selected supported provider.

This is a manual integration check: it opens a visible persistent browser and
may require the user to sign in.  It never uses an API key.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path
import sys

from browser_ai_client import BrowserAIClient, BrowserAIError


DEFAULT_PROMPT = (
    "Ты эксперт по перепродаже бывших в употреблении товаров на OLX.pt. "
    "За сколько можно продать наушники JBL Wave Buds 2 в хорошем состоянии? "
    "Дай цену в евро, краткое обоснование и стратегию размещения объявления."
)


async def run(args: argparse.Namespace) -> int:
    client = BrowserAIClient(
        [args.provider],
        headless=args.headless,
        profile_dir=args.profile_dir,
        timeout=args.timeout,
        debug_dir=args.debug_dir,
    )
    try:
        await client.start()
        response = await client.ask(args.prompt)
        if args.response_file:
            args.response_file.parent.mkdir(parents=True, exist_ok=True)
            args.response_file.write_text(response, encoding="utf-8")
        print(response)
        print(f"\nProvider: {client.current_provider}")
        return 0
    except BrowserAIError as error:
        print(f"Browser AI error: {error}")
        if error.debug_screenshot:
            print(f"Debug screenshot: {error.debug_screenshot}")
        return 2
    finally:
        await client.stop()


def main() -> int:
    # A Windows console can use cp1251, while browser responses may contain
    # symbols outside that code page.  Keep the live check from failing after
    # a successful response; the optional response file is always UTF-8.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=BrowserAIClient.supported_providers(), default="perplexity")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--timeout", type=float, default=65)
    parser.add_argument("--profile-dir", type=Path, default=Path(".browser_profiles"))
    parser.add_argument("--debug-dir", type=Path, default=Path("debug/live-query"))
    parser.add_argument("--response-file", type=Path, help="Save the UTF-8 response for inspection")
    parser.add_argument("--headless", action="store_true", help="Use only after manual login is already saved")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
