"""Check count-only responses and failures through the real HTTP transport."""

import asyncio
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


class FixtureServer(ThreadingHTTPServer):
    calls: list[str]
    recipe_page: object
    recipe_status: int = 200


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
            status, payload = 200, {}
        elif url.path == "/api/recipes":
            status, payload = self.server.recipe_status, self.server.recipe_page
        else:
            return self.send_error(404)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


class RecipeCountTest(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def mealie_session(self):
        host = "127.0.0.1"
        backend = FixtureServer((host, 0), Backend)
        backend.calls = []
        backend.recipe_page = {
            "total": 23,
            "perPage": 1,
            "page": 1,
            "items": [{"name": "Soup", "id": "sample"}],
        }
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
                    async with streamablehttp_client(f"{base_url}/mcp") as streams:
                        async with ClientSession(*streams[:2]) as session:
                            info = await session.initialize()
                            self.assertEqual(info.serverInfo.name, "mealie")
                            yield session, backend
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

    def assert_recipe_read(self, path: str, search: str | None = None):
        url = urlsplit(path)
        self.assertEqual(url.path, "/api/recipes")
        query = parse_qs(url.query)
        self.assertEqual(query["page"], ["1"])
        self.assertEqual(query["perPage"], ["1"])
        self.assertEqual(query.get("search"), [search] if search is not None else None)

    async def test_recipe_count(self):
        async with self.mealie_session() as (session, backend):
            tools = {t.name: t for t in (await session.list_tools()).tools}
            tool = tools["get_recipe_count"]
            assert tool.annotations is not None
            self.assertTrue(tool.annotations.readOnlyHint)
            self.assertEqual(set(tool.inputSchema["properties"]), {"search"})

            for search, total in ((None, 23), ("peas & carrots", 0)):
                with self.subTest(search=search):
                    if search is not None:
                        backend.recipe_page = {"total": 0, "items": []}
                    args = {} if search is None else {"search": search}
                    before = len(backend.calls)
                    result = await session.call_tool("get_recipe_count", args)
                    self.assertFalse(result.isError)
                    self.assertEqual(result.structuredContent, {"count": total})
                    self.assertEqual(len(result.content), 1)
                    assert result.content[0].type == "text"
                    self.assertEqual(json.loads(result.content[0].text), {"count": total})
                    self.assertEqual(len(backend.calls), before + 1)
                    self.assert_recipe_read(backend.calls[-1], search)

    async def test_recipe_count_errors(self):
        async with self.mealie_session() as (session, backend):
            for status, payload in (
                (200, {}),
                (200, []),
                (200, "not a page"),
                (200, {"total": None}),
                (200, {"total": -1}),
                (200, {"total": True}),
                (200, {"total": False}),
                (200, {"total": 1.0}),
                (200, {"total": "5"}),
                (503, {"detail": "backend-only detail"}),
            ):
                with self.subTest(status=status, payload=payload):
                    backend.recipe_status, backend.recipe_page = status, payload
                    result = await session.call_tool("get_recipe_count", {})
                    self.assertTrue(result.isError)
                    self.assertIsNone(result.structuredContent)
                    self.assertNotIn("backend-only detail", result.model_dump_json())
                    self.assertEqual(len(result.content), 1)
                    assert result.content[0].type == "text"
                    self.assertIn("Unable to count recipes", result.content[0].text)
