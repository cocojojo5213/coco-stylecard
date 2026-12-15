"""End-to-end stdio MCP → loopback HTTP smoke test without provider credentials."""
import asyncio
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from stylecard.hosted import create_app


async def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        env = {"STYLECARD_API_ONLY": "1", "STYLECARD_API_TOKEN": "local-test"}
        with patch.dict(os.environ, env, clear=True):
            app = create_app()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Server stopped")
                await asyncio.sleep(0.02)
            env.update(STYLECARD_IMAGE_ROOT=str(Path("docs").resolve()),
                       STYLECARD_SERVER=f"http://127.0.0.1:{sock.getsockname()[1]}")
            params = StdioServerParameters(command=sys.executable, args=["-m", "stylecard.bridge"], env=env)
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                assert {t.name for t in (await client.list_tools()).tools} == {"capabilities", "palettes", "region_palette"}
                info = await client.call_tool("capabilities", {})
                assert info.structuredContent and info.structuredContent["api_only"], info
                assert "pose" in info.structuredContent and "visual_study" in info.structuredContent
                result = await client.call_tool("palettes", {"paths": ["sunset.png", "tidal-light.png"]})
                assert result.structuredContent["failed"] == 0
                assert result.structuredContent["results"][0]["visual"][0]["attention"]["peaks"]
                assert result.structuredContent["results"][0]["visual"][0]["schema"] == 1
                area = await client.call_tool("region_palette", {"path": "sunset.png", "box": [0, 0, 64, 32], "exclude": [[0, 0, 32, 32]]})
                assert area.structuredContent["visual"][0]["visible"] == .5
                assert area.structuredContent["width"] == 64
                if info.structuredContent["visual_study"]:
                    assert "frame" in area.structuredContent["visual"][0]["study"]
                assert (await client.call_tool("palettes", {"paths": ["../README.md"]})).isError
                print("MCP smoke passed")
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), 30))
