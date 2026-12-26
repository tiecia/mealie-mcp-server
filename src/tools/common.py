"""Shared tool helpers. Upstream response bodies are never returned in errors."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from mealie import ImportRejected, MealieError

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
DELETE = ToolAnnotations(readOnlyHint=False, destructiveHint=True)


def call(action: str, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return function(*args, **kwargs)
    except ImportRejected as exc:
        raise ToolError(str(exc)) from exc
    except MealieError as exc:
        raise ToolError(f"Unable to {action} (HTTP {exc.status_code})") from exc
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError(f"Unable to {action}") from exc


def drop_none(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def ref(value: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if len(value) == 36 and value.count("-") == 4:
        return {"id": value}
    return {"slug": value}
