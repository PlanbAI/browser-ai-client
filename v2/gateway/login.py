"""Open a persistent profile for the operator; never enter credentials programmatically."""
import argparse
import asyncio
import signal
from .browser import BrowserAdapter
from .providers import PROVIDERS
from .settings import Settings


async def main(name):
    settings = Settings.load()
    adapter = BrowserAdapter(name, PROVIDERS[name], settings)
    try:
        await adapter.start()
        page = adapter.context.pages[0] if adapter.context.pages else await adapter.context.new_page()
        await page.goto(adapter.provider.url, wait_until='domcontentloaded', timeout=30000)
        print('Complete login manually, then stop this service before starting the API.', flush=True)
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await stop.wait()
    finally:
        await adapter.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('provider', choices=PROVIDERS)
    asyncio.run(main(parser.parse_args().provider))
