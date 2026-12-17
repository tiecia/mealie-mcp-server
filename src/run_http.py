"""Streamable HTTP entrypoint. Keep server.py's stdio behavior unchanged."""

from starlette.requests import Request
from starlette.responses import PlainTextResponse

from server import mcp


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request: Request) -> PlainTextResponse:
    """Check the HTTP process without opening a session or querying Mealie."""
    return PlainTextResponse("ok\n", headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
