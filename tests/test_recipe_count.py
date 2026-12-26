"""get_recipes returns the Mealie page and does not echo upstream error bodies."""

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


class RecipeListTest(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def mealie_session(self):
        host = "127.0.0.1"
        backend = FixtureServer((host, 0), Backend)
        backend.calls = []
        backend.recipe_page = {
            "page": 1,
            "perPage": 1,
            "total": 23,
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

    async def test_recipe_list_returns_total(self):
        async with self.mealie_session() as (session, backend):
            tools = {t.name: t for t in (await session.list_tools()).tools}
            self.assertTrue(tools["get_recipes"].annotations.readOnlyHint)
            result = await session.call_tool("get_recipes", {"page": 1, "per_page": 1})
            self.assertFalse(result.isError)
            data = result.structuredContent
            assert data is not None
            page = data.get("result", data)
            self.assertEqual(page["total"], 23)
            self.assertEqual(page["items"][0]["id"], "sample")
            query = parse_qs(urlsplit(backend.calls[-1]).query)
            self.assertEqual(query["page"], ["1"])
            self.assertEqual(query["perPage"], ["1"])

    async def test_recipe_list_hides_upstream_body(self):
        async with self.mealie_session() as (session, backend):
            backend.recipe_status = 503
            backend.recipe_page = {"detail": "backend-only detail"}
            result = await session.call_tool("get_recipes", {})
            self.assertTrue(result.isError)
            self.assertIsNone(result.structuredContent)
            self.assertNotIn("backend-only detail", result.model_dump_json())
            self.assertIn("Unable to list recipes", result.content[0].text)
