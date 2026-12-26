"""HTTP client for one Mealie user API token.

The token is sent as ``Authorization: Bearer``. Mealie resolves the current
user, group, and household from that token. This client never selects a user.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger("mealie-mcp")


class MealieError(Exception):
    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(f"Mealie request failed (HTTP {status_code})")


class MealieClient:
    def __init__(self, base_url: str, api_key: str):
        if not base_url or not api_key:
            raise ValueError("MEALIE_BASE_URL and MEALIE_API_KEY are required")
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60.0,
            follow_redirects=False,
        )
        self.request("GET", "/api/app/about")

    def close(self) -> None:
        self._client.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        logger.info({"message": "Mealie request", "method": method, "path": path})
        try:
            response = self._client.request(
                method,
                path,
                params=_params(params),
                json=json,
                data=data,
                files=files,
                timeout=timeout,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise MealieError(exc.response.status_code) from exc
        except httpx.HTTPError as exc:
            raise MealieError(0) from exc
        if response.status_code == 204 or not response.content:
            return {"success": True}
        try:
            body = response.json()
        except ValueError:
            return {"success": True, "text": response.text}
        return {"success": True} if body is None else body

    def current_user(self) -> dict[str, Any]:
        user = self.request("GET", "/api/users/self")
        if not isinstance(user, dict) or not user.get("id"):
            raise MealieError(502)
        return user

    def page(
        self,
        path: str,
        *,
        page: int | None = None,
        per_page: int | None = None,
        search: str | None = None,
        order_by: str | None = None,
        order_direction: str | None = None,
        query_filter: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> Any:
        params: dict[str, Any] = {
            "page": page,
            "perPage": per_page,
            "search": search,
            "orderBy": order_by,
            "orderDirection": order_direction,
            "queryFilter": query_filter,
        }
        if extra:
            params.update(extra)
        return self.request("GET", path, params=params)


def _params(params: dict[str, Any] | None) -> list[tuple[str, str]] | None:
    if not params:
        return None
    pairs: list[tuple[str, str]] = []
    for key, value in params.items():
        if value is None:
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            if item is None:
                continue
            if isinstance(item, bool):
                pairs.append((key, "true" if item else "false"))
            else:
                pairs.append((key, str(item)))
    return pairs or None


def read_upload(path: str) -> tuple[str, bytes]:
    file_path = Path(path)
    if not file_path.is_file():
        raise ValueError(f"File not found: {path}")
    return file_path.name, file_path.read_bytes()
