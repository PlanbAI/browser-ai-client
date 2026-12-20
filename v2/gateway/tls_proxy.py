"""Small TLS-terminating TCP proxy to the central HTTP gateway."""
import asyncio
import logging
import os
import ssl

log = logging.getLogger("gateway.tls_proxy")


async def _pipe(reader, writer):
    try:
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.write_eof()
        except (AttributeError, ConnectionError, OSError):
            pass


async def _handle(client_reader, client_writer, upstream_host, upstream_port):
    upstream_writer = None
    tasks = []
    try:
        upstream_reader, upstream_writer = await asyncio.open_connection(
            upstream_host, upstream_port)
        tasks = [
            asyncio.create_task(_pipe(client_reader, upstream_writer)),
            asyncio.create_task(_pipe(upstream_reader, client_writer)),
        ]
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    except (ConnectionError, OSError):
        log.warning("TLS proxy could not reach the central gateway")
    finally:
        if upstream_writer is not None:
            upstream_writer.close()
            try:
                await upstream_writer.wait_closed()
            except (ConnectionError, OSError):
                pass
        client_writer.close()
        try:
            await client_writer.wait_closed()
        except (ConnectionError, OSError):
            pass


async def serve():
    cert = os.environ.get("TLS_CERT_FILE", "/data/tls/gateway-cert.pem")
    key = os.environ.get("TLS_KEY_FILE", "/data/tls/gateway-key.pem")
    host = os.environ.get("GATEWAY_UPSTREAM_HOST", "ai-gateway")
    upstream_port = int(os.environ.get("GATEWAY_UPSTREAM_PORT", "8000"))
    listen_host = os.environ.get("TLS_PROXY_HOST", "0.0.0.0")
    listen_port = int(os.environ.get("TLS_PROXY_PORT", "8443"))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    server = await asyncio.start_server(
        lambda r, w: _handle(r, w, host, upstream_port),
        listen_host, listen_port, ssl=context, limit=65536)
    log.info("TLS proxy listening on %s:%s and forwarding to central gateway", listen_host, listen_port)
    async with server:
        await server.serve_forever()


def main():
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    asyncio.run(serve())


if __name__ == "__main__":
    main()
