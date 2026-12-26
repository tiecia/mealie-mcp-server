"""Exercise the production transport against a loopback-only Mealie fixture."""

import asyncio
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


class FixtureServer(ThreadingHTTPServer):
    calls: list[str]


class Backend(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        assert isinstance(self.server, FixtureServer)
        self.server.calls.append(self.path)
        url = urlsplit(self.path)
        if self.headers.get("Authorization") != "Bearer fixture":
            return self.send_error(401)
        if url.path == "/api/app/about":
            payload = {}
        elif url.path == "/api/recipes":
            payload = {"page": 1, "items": [{"name": "Soup", "id": "sample"}]}
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


class HttpTest(unittest.IsolatedAsyncioTestCase):
    async def test_mealie_read(self):
        host = "127.0.0.1"
        backend = FixtureServer((host, 0), Backend)
        backend.calls = []
        self.addCleanup(backend.server_close)
        threading.Thread(target=backend.serve_forever, daemon=True).start()
        self.addCleanup(backend.shutdown)
        with socket.socket() as s:
            s.bind((host, 0))
            port = s.getsockname()[1]
        runner = Path(__file__).resolve().parents[1] / "src/run_http.py"
        with tempfile.TemporaryDirectory() as cwd:
            process = subprocess.Popen(
                [sys.executable, str(runner)],
                env={
                    "MEALIE_BASE_URL": f"http://{host}:{backend.server_port}",
                    "MEALIE_API_KEY": "fixture",
                    "FASTMCP_HOST": host,
                    "FASTMCP_PORT": str(port),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                cwd=cwd,
            )
            try:
                async with asyncio.timeout(60):
                    while True:
                        self.assertIsNone(process.poll(), "HTTP entrypoint exited")
                        try:
                            _, writer = await asyncio.open_connection(host, port)
                        except OSError:
                            await asyncio.sleep(0.05)
                            continue
                        writer.close()
                        await writer.wait_closed()
                        break
                    base_url = f"http://{host}:{port}"
                    async with httpx.AsyncClient(base_url=base_url, trust_env=False) as client:
                        health = await client.get("/healthz")
                        self.assertEqual(health.status_code, 200)
                        self.assertEqual(health.content, b"ok\n")
                        self.assertEqual(health.headers["cache-control"], "no-store")
                        self.assertNotIn("mcp-session-id", health.headers)
                        self.assertEqual((await client.post("/healthz")).status_code, 405)
                    self.assertEqual(backend.calls, ["/api/app/about"])
                    async with streamablehttp_client(f"{base_url}/mcp") as streams:
                        async with ClientSession(*streams[:2]) as session:
                            info = await session.initialize()
                            self.assertEqual(info.serverInfo.name, "mealie")
                            tools = {t.name for t in (await session.list_tools()).tools}
                            self.assertTrue(
                                {
                                    "get_recipes",
                                    "search_recipes",
                                    "import_recipe",
                                    "list_tags",
                                    "patch_recipe",
                                    "get_recipe_count",
                                }
                                <= tools
                            )
                            response = await session.call_tool(
                                "get_recipes", {"page": 1, "per_page": 1}
                            )
                            self.assertFalse(response.isError)
                            data = response.structuredContent
                            assert data is not None
                            self.assertEqual(data.get("result", data)["items"][0]["id"], "sample")
                self.assertEqual(len(backend.calls), 2)
                self.assertEqual(backend.calls[0], "/api/app/about")
                query = parse_qs(urlsplit(backend.calls[1]).query)
                self.assertEqual(query["page"], ["1"])
                self.assertEqual(query["perPage"], ["1"])
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
