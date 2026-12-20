import asyncio

from gateway.tls_proxy import _handle


def test_tls_proxy_forwards_http_stream_to_central_gateway():
    async def run():
        async def upstream(reader, writer):
            data = await reader.read(4096)
            writer.write(b"central:" + data)
            await writer.drain()
            writer.close()

        upstream_server = await asyncio.start_server(upstream, "127.0.0.1", 0)
        upstream_port = upstream_server.sockets[0].getsockname()[1]
        proxy_server = await asyncio.start_server(
            lambda reader, writer: _handle(reader, writer, "127.0.0.1", upstream_port),
            "127.0.0.1", 0)
        proxy_port = proxy_server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
            writer.write(b"GET /workers/v1/connect HTTP/1.1\r\n")
            await writer.drain()
            assert await reader.read() == b"central:GET /workers/v1/connect HTTP/1.1\r\n"
            writer.close()
            await writer.wait_closed()
        finally:
            proxy_server.close()
            upstream_server.close()
            await proxy_server.wait_closed()
            await upstream_server.wait_closed()

    asyncio.run(run())
