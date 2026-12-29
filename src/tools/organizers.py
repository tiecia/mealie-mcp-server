"""Organizer tools. Same verbs for each resource Mealie actually exposes."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from mealie import MealieClient
from mealie.ingredients import append_aliases, catalog, names, normalize, search_catalog

from .common import DELETE, READ, WRITE, call


def _food_substitutions(choices: Any, item_id: str) -> tuple[list[dict], set[str]]:
    """Normalize before PUT: Mealie silently prunes empty and duplicate rows."""
    if not isinstance(choices, list) or not all(isinstance(s, dict) for s in choices):
        raise ValueError("Food substitutions must be a list of objects")
    rows = []
    ids: set[str] = set()
    allowed = {
        "substituteFoodId",
        "substitute_food_id",
        "note",
        "substituteFood",
        "substitute_food",
    }
    for sub in choices:
        if sub.keys() - allowed:
            raise ValueError("Use substituteFoodId or substitute_food_id and/or note")
        uid = sub.get("substituteFoodId", sub.get("substitute_food_id"))
        if uid != sub.get("substitute_food_id", uid):
            raise ValueError("Conflicting substitute food IDs")
        for key in ("substituteFood", "substitute_food"):
            joined = sub.get(key)
            if joined is not None and (
                not isinstance(joined, dict) or not uid or joined.get("id") != uid
            ):
                raise ValueError("Joined substitute food requires its matching ID")
        note = sub.get("note")
        if note is not None and not isinstance(note, str):
            raise ValueError("Substitution note must be text")
        row = {"note": note} if "note" in sub else {}
        if uid is not None:
            if (
                not isinstance(uid, str)
                or not uid.strip()
                or uid == item_id
                or uid in ids
            ):
                raise ValueError("Invalid or duplicate substitute food ID")
            ids.add(uid)
            row["substituteFoodId"] = uid
        elif not note or not note.strip():
            raise ValueError("A substitution requires a food ID or a note")
        rows.append(row)
    return rows, ids


def register_organizer_tools(mcp: FastMCP, mealie: MealieClient) -> None:
    specs = (
        {
            "singular": "category",
            "plural": "categories",
            "base": "/api/organizers/categories",
            "slug": True,
            "empty": True,
            "merge": ("POST", "/api/organizers/categories/merge", "ids"),
        },
        {
            "singular": "tag",
            "plural": "tags",
            "base": "/api/organizers/tags",
            "slug": True,
            "empty": True,
            "merge": ("POST", "/api/organizers/tags/merge", "ids"),
        },
        {
            "singular": "food",
            "plural": "foods",
            "base": "/api/foods",
            "slug": False,
            "empty": True,
            "merge": ("PUT", "/api/foods/merge", "foods"),
        },
        {
            "singular": "unit",
            "plural": "units",
            "base": "/api/units",
            "slug": False,
            "empty": False,
            "merge": ("PUT", "/api/units/merge", "units"),
        },
        {
            "singular": "tool",
            "plural": "tools",
            "base": "/api/organizers/tools",
            "slug": True,
            "empty": True,
            "merge": ("POST", "/api/organizers/tools/merge", "ids"),
        },
        {
            "singular": "label",
            "plural": "labels",
            "base": "/api/groups/labels",
            "slug": False,
            "empty": True,
            "merge": ("POST", "/api/groups/labels/merge", "ids"),
        },
    )
    for spec in specs:
        _register(mcp, mealie, spec)


def _register(mcp: FastMCP, mealie: MealieClient, spec: dict[str, Any]) -> None:
    singular = spec["singular"]
    plural = spec["plural"]
    base = spec["base"]
    ingredient = singular in {"food", "unit"}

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
            search_catalog if ingredient and search else mealie.page,
            *((mealie, base) if ingredient and search else (base,)),
            page=page,
            per_page=per_page,
            search=search,
            order_by=order_by,
            order_direction=order_direction,
            query_filter=query_filter,
        )

    list_items.__doc__ = (
        f"List {plural}. Search matches names, not display-only labels."
    )
    if ingredient:
        list_items.__doc__ = f"Search {plural} by name, plural, alias or abbreviation. Matches are paginated after filtering."
    mcp.tool(name=f"list_{plural}", annotations=READ)(list_items)

    def get_item(item_id: str) -> dict[str, Any]:
        return call(f"get {singular}", mealie.request, "GET", f"{base}/{item_id}")

    get_item.__doc__ = f"Get one {singular} by id."
    mcp.tool(name=f"get_{singular}", annotations=READ)(get_item)

    if spec["slug"]:

        def get_by_slug(slug: str) -> dict[str, Any]:
            return call(f"get {singular}", mealie.request, "GET", f"{base}/slug/{slug}")

        get_by_slug.__doc__ = f"Get one {singular} by slug."
        mcp.tool(name=f"get_{singular}_by_slug", annotations=READ)(get_by_slug)

    if spec["empty"]:

        def list_empty() -> Any:
            return call(f"list empty {plural}", mealie.request, "GET", f"{base}/empty")

        list_empty.__doc__ = f"List {plural} that are not used by a recipe."
        mcp.tool(name=f"list_empty_{plural}", annotations=READ)(list_empty)

    def create_item(name: str, fields: dict[str, Any] | None = None) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            payload = {**(fields or {}), "name": name.strip()}
            if not payload["name"]:
                raise ValueError("Name cannot be blank")
            if not ingredient:
                return mealie.request("POST", base, json=payload)
            if {"id", "name", "groupId"} & (fields or {}).keys():
                raise ValueError("Pass name separately and omit identity fields")
            requested = names(payload)
            matches = [row for row in catalog(mealie, base) if requested & names(row)]
            if matches:
                if len(matches) == 1 and normalize(name) in names(matches[0]):
                    return {**matches[0], "created": False}
                raise ValueError(
                    f"Conflicting {singular} name or alias; check list_{plural} before creating"
                )
            return {**mealie.request("POST", base, json=payload), "created": True}

        return call(f"create {singular}", run)

    create_item.__doc__ = (
        f"Create a {singular}. Optional fields are passed through to Mealie "
        "and must use Mealie's field names."
    )
    if ingredient:
        create_item.__doc__ += " An existing exact name, plural, abbreviation or alias returns created=false without applying fields."
    mcp.tool(name=f"create_{singular}", annotations=WRITE)(create_item)

    def update(
        item_id: str,
        name: str | None,
        fields: dict[str, Any] | None,
        additions: list[str] | None = None,
    ) -> dict[str, Any]:
        current = mealie.request("GET", f"{base}/{item_id}")
        if not isinstance(current, dict) or current.get("id") != item_id:
            raise ValueError(f"Wrong or missing {singular} ID")
        if {"id", "groupId", "householdId", "name"} & (fields or {}).keys():
            raise ValueError("Pass name separately and omit identity fields")
        payload = {**current, **(fields or {})}
        if name is not None:
            if not name.strip():
                raise ValueError("Name cannot be blank")
            payload["name"] = name.strip()
        if ingredient:
            if additions is not None:
                if "aliases" in (fields or {}):
                    raise ValueError("Choose add_aliases or fields.aliases, not both")
                payload["aliases"] = append_aliases(payload, additions)
            substitute_ids: set[str] = set()
            if singular == "food" and "substitutions" in payload:
                payload["substitutions"], substitute_ids = _food_substitutions(
                    payload["substitutions"], item_id
                )
            new_names = names(payload) - names(current)
            if new_names or substitute_ids:
                rows = catalog(mealie, base)
                if substitute_ids - {row["id"] for row in rows}:
                    raise ValueError("Unknown substitute food ID")
                if new_names and any(
                    new_names & names(other) for other in rows if other["id"] != item_id
                ):
                    raise ValueError(
                        f"Name or alias already used by another {singular}"
                    )
            # Drop output-only fields and joined records, not IDs or on-hand state.
            for key in ("createdAt", "updatedAt", "recipeCount", "label", "groupId"):
                payload.pop(key, None)

        return mealie.request("PUT", f"{base}/{item_id}", json=payload)

    def update_item(
        item_id: str, name: str | None = None, fields: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return call(f"update {singular}", update, item_id, name, fields)

    def update_ingredient(
        item_id: str,
        name: str | None = None,
        fields: dict[str, Any] | None = None,
        add_aliases: list[str] | None = None,
    ) -> dict[str, Any]:
        return call(f"update {singular}", update, item_id, name, fields, add_aliases)

    update_item.__doc__ = (
        f"Update a {singular}. Fetches it first so omitted fields are kept."
    )
    update_ingredient.__doc__ = (
        update_item.__doc__
        + " Use add_aliases to append unique aliases; fields.aliases replaces them."
    )
    mcp.tool(name=f"update_{singular}", annotations=WRITE)(
        update_ingredient if ingredient else update_item
    )

    def delete_item(item_id: str) -> dict[str, Any]:
        return call(f"delete {singular}", mealie.request, "DELETE", f"{base}/{item_id}")

    delete_item.__doc__ = f"Delete a {singular}."
    mcp.tool(name=f"delete_{singular}", annotations=DELETE)(delete_item)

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
    mcp.tool(name=f"merge_{plural}", annotations=DELETE)(merge_items)
