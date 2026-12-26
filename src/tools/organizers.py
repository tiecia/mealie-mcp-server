"""Organizer tools. Same verbs for each resource Mealie actually exposes."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from mealie import MealieClient

from .common import DELETE, READ, WRITE, call


def register_organizer_tools(mcp: FastMCP, mealie: MealieClient) -> None:
    specs = (
        {"singular": "category", "plural": "categories", "base": "/api/organizers/categories", "slug": True, "empty": True, "merge": ("POST", "/api/organizers/categories/merge", "ids")},
        {"singular": "tag", "plural": "tags", "base": "/api/organizers/tags", "slug": True, "empty": True, "merge": ("POST", "/api/organizers/tags/merge", "ids")},
        {"singular": "food", "plural": "foods", "base": "/api/foods", "slug": False, "empty": True, "merge": ("PUT", "/api/foods/merge", "foods")},
        {"singular": "unit", "plural": "units", "base": "/api/units", "slug": False, "empty": False, "merge": ("PUT", "/api/units/merge", "units")},
        {"singular": "tool", "plural": "tools", "base": "/api/organizers/tools", "slug": True, "empty": True, "merge": ("POST", "/api/organizers/tools/merge", "ids")},
        {"singular": "label", "plural": "labels", "base": "/api/groups/labels", "slug": False, "empty": True, "merge": ("POST", "/api/groups/labels/merge", "ids")},
    )
    for spec in specs:
        _register(mcp, mealie, spec)


PINNED = {
    "get_category",
    "get_category_by_slug",
    "create_category",
    "update_category",
    "delete_category",
    "get_tag",
    "get_tag_by_slug",
    "create_tag",
    "update_tag",
    "delete_tag",
}


def _expose(mcp: FastMCP, name: str, fn: Any, annotations: Any) -> None:
    if name not in PINNED:
        mcp.tool(name=name, annotations=annotations)(fn)


def _register(mcp: FastMCP, mealie: MealieClient, spec: dict[str, Any]) -> None:
    singular = spec["singular"]
    plural = spec["plural"]
    base = spec["base"]

    def list_items(
        page: int | None = None,
        per_page: int | None = None,
        search: str | None = None,
        order_by: str | None = None,
        order_direction: str | None = None,
        query_filter: str | None = None,
    ) -> Any:
        return call(
            f"list {plural}",
            mealie.page,
            base,
            page=page,
            per_page=per_page,
            search=search,
            order_by=order_by,
            order_direction=order_direction,
            query_filter=query_filter,
        )

    list_items.__doc__ = f"List {plural}. Search matches names, not display-only labels."
    _expose(mcp, f"list_{plural}", list_items, READ)

    def get_item(item_id: str) -> dict[str, Any]:
        return call(f"get {singular}", mealie.request, "GET", f"{base}/{item_id}")

    get_item.__doc__ = f"Get one {singular} by id."
    _expose(mcp, f"get_{singular}", get_item, READ)

    if spec["slug"]:
        def get_by_slug(slug: str) -> dict[str, Any]:
            return call(
                f"get {singular}", mealie.request, "GET", f"{base}/slug/{slug}"
            )

        get_by_slug.__doc__ = f"Get one {singular} by slug."
        _expose(mcp, f"get_{singular}_by_slug", get_by_slug, READ)

    if spec["empty"]:
        def list_empty() -> Any:
            return call(f"list empty {plural}", mealie.request, "GET", f"{base}/empty")

        list_empty.__doc__ = f"List {plural} that are not used by a recipe."
        _expose(mcp, f"list_empty_{plural}", list_empty, READ)

    def create_item(name: str, fields: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {"name": name, **(fields or {})}
        return call(f"create {singular}", mealie.request, "POST", base, json=payload)

    create_item.__doc__ = (
        f"Create a {singular}. Optional fields are passed through to Mealie "
        "and must use Mealie's field names."
    )
    _expose(mcp, f"create_{singular}", create_item, WRITE)

    def update_item(
        item_id: str, name: str | None = None, fields: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        def run() -> Any:
            current = mealie.request("GET", f"{base}/{item_id}")
            if not isinstance(current, dict):
                raise ValueError(f"{singular} was not an object")
            if name is not None:
                current["name"] = name
            current.update(fields or {})
            return mealie.request("PUT", f"{base}/{item_id}", json=current)

        return call(f"update {singular}", run)

    update_item.__doc__ = f"Update a {singular}. Fetches it first so omitted fields are kept."
    _expose(mcp, f"update_{singular}", update_item, WRITE)

    def delete_item(item_id: str) -> dict[str, Any]:
        return call(f"delete {singular}", mealie.request, "DELETE", f"{base}/{item_id}")

    delete_item.__doc__ = f"Delete a {singular}."
    _expose(mcp, f"delete_{singular}", delete_item, DELETE)

    method, path, style = spec["merge"]

    def merge_items(from_id: str, to_id: str) -> dict[str, Any]:
        if style == "foods":
            payload = {"fromFood": from_id, "toFood": to_id}
        elif style == "units":
            payload = {"fromUnit": from_id, "toUnit": to_id}
        else:
            payload = {"fromId": from_id, "toId": to_id}
        return call(f"merge {plural}", mealie.request, method, path, json=payload)

    merge_items.__doc__ = f"Merge one {singular} into another. The source is removed."
    _expose(mcp, f"merge_{plural}", merge_items, WRITE)
