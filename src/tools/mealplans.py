"""Meal-plan tools. Bulk create loops because Mealie has no bulk endpoint."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from mealie import MealieClient, MealieError

from .common import DELETE, READ, WRITE, call, drop_none

_ENTRY_TYPES = {"breakfast", "lunch", "dinner", "side", "snack", "drink", "dessert"}


def register_mealplan_tools(mcp: FastMCP, mealie: MealieClient) -> None:
    @mcp.tool(annotations=READ)
    def list_mealplans(
        start_date: str | None = None,
        end_date: str | None = None,
        include_week_entries: bool | None = None,
        page: int | None = None,
        per_page: int | None = None,
        order_by: str | None = None,
        order_direction: str | None = None,
        query_filter: str | None = None,
    ) -> Any:
        """List meal-plan entries for the token user's household."""
        return call(
            "list meal plans",
            mealie.page,
            "/api/households/mealplans",
            page=page,
            per_page=per_page,
            order_by=order_by,
            order_direction=order_direction,
            query_filter=query_filter,
            extra=drop_none(
                {
                    "start_date": start_date,
                    "end_date": end_date,
                    "include_week_entries": include_week_entries,
                }
            ),
        )

    @mcp.tool(annotations=READ)
    def get_todays_mealplan() -> Any:
        """Get today's meal-plan entries."""
        return call(
            "get today's meal plan",
            mealie.request,
            "GET",
            "/api/households/mealplans/today",
        )

    @mcp.tool(annotations=READ)
    def get_mealplan(item_id: str) -> dict[str, Any]:
        """Get one meal-plan entry."""
        return call(
            "get meal plan",
            mealie.request,
            "GET",
            f"/api/households/mealplans/{item_id}",
        )

    @mcp.tool(annotations=WRITE, name="create_mealplan_entry")
    def create_mealplan(
        date: str,
        entry_type: str = "dinner",
        recipe_id: str | None = None,
        title: str | None = None,
        text: str | None = None,
        end_date: str | None = None,
        recipe_scale: float | None = None,
    ) -> dict[str, Any]:
        """Create one meal-plan entry. Dates are YYYY-MM-DD."""

        def run() -> Any:
            _entry_type(entry_type)
            return mealie.request(
                "POST",
                "/api/households/mealplans",
                json=drop_none(
                    {
                        "date": date,
                        "entryType": entry_type,
                        "recipeId": recipe_id,
                        "title": title,
                        "text": text,
                        "endDate": end_date,
                        "recipeScale": recipe_scale,
                    }
                ),
            )

        return call("create meal plan", run)

    @mcp.tool(annotations=WRITE)
    def create_mealplans(entries: list[dict[str, Any]]) -> dict[str, Any]:
        """Create several meal-plan entries. Mealie has no bulk endpoint, so this loops.

        Each entry needs date and may include entryType, recipeId, title, text,
        endDate, and recipeScale.
        """

        def run() -> dict[str, Any]:
            created = []
            for index, entry in enumerate(entries):
                if "date" not in entry:
                    raise ValueError("Each meal-plan entry needs date")
                if "entryType" in entry:
                    _entry_type(entry["entryType"])
                try:
                    created.append(
                        mealie.request("POST", "/api/households/mealplans", json=entry)
                    )
                except MealieError as exc:
                    raise ValueError(
                        f"Created {len(created)} meal-plan entries before entry {index + 1} failed (HTTP {exc.status_code})"
                    ) from exc
            return {"created": created, "count": len(created)}

        return call("create meal plans", run)

    @mcp.tool(annotations=WRITE)
    def update_mealplan(
        item_id: str,
        date: str | None = None,
        entry_type: str | None = None,
        recipe_id: str | None = None,
        title: str | None = None,
        text: str | None = None,
        end_date: str | None = None,
        recipe_scale: float | None = None,
    ) -> dict[str, Any]:
        """Update one meal-plan entry. Fetches it first so omitted fields are kept."""

        def run() -> Any:
            current = mealie.request("GET", f"/api/households/mealplans/{item_id}")
            if not isinstance(current, dict):
                raise ValueError("Meal plan was not an object")
            if entry_type is not None:
                _entry_type(entry_type)
            payload = {
                "date": date or current.get("date"),
                "id": current.get("id"),
                "groupId": current.get("groupId"),
                "userId": current.get("userId"),
                "entryType": entry_type or current.get("entryType"),
                "title": current.get("title") if title is None else title,
                "text": current.get("text") if text is None else text,
                "recipeId": current.get("recipeId") if recipe_id is None else recipe_id,
                "endDate": current.get("endDate") if end_date is None else end_date,
                "recipeScale": current.get("recipeScale") if recipe_scale is None else recipe_scale,
            }
            return mealie.request(
                "PUT", f"/api/households/mealplans/{item_id}", json=drop_none(payload)
            )

        return call("update meal plan", run)

    @mcp.tool(annotations=DELETE)
    def delete_mealplan(item_id: str) -> dict[str, Any]:
        """Delete one meal-plan entry."""
        return call(
            "delete meal plan",
            mealie.request,
            "DELETE",
            f"/api/households/mealplans/{item_id}",
        )

    @mcp.tool(annotations=WRITE)
    def create_random_meal(
        date: str, entry_type: str = "dinner"
    ) -> dict[str, Any]:
        """Create a random meal-plan entry for a date."""

        def run() -> Any:
            _entry_type(entry_type)
            return mealie.request(
                "POST",
                "/api/households/mealplans/random",
                json={"date": date, "entryType": entry_type},
            )

        return call("create random meal", run)

    @mcp.tool(annotations=READ)
    def list_mealplan_rules(
        page: int | None = None,
        per_page: int | None = None,
        query_filter: str | None = None,
    ) -> Any:
        """List meal-plan rules."""
        return call(
            "list meal plan rules",
            mealie.page,
            "/api/households/mealplans/rules",
            page=page,
            per_page=per_page,
            query_filter=query_filter,
        )

    @mcp.tool(annotations=READ)
    def get_mealplan_rule(item_id: str) -> dict[str, Any]:
        """Get one meal-plan rule."""
        return call(
            "get meal plan rule",
            mealie.request,
            "GET",
            f"/api/households/mealplans/rules/{item_id}",
        )

    @mcp.tool(annotations=WRITE)
    def create_mealplan_rule(
        day: str, entry_type: str, query_filter_string: str
    ) -> dict[str, Any]:
        """Create a meal-plan rule. day is a weekday name. entry_type is a meal slot."""

        def run() -> Any:
            _entry_type(entry_type)
            return mealie.request(
                "POST",
                "/api/households/mealplans/rules",
                json={
                    "day": day,
                    "entryType": entry_type,
                    "queryFilterString": query_filter_string,
                },
            )

        return call("create meal plan rule", run)

    @mcp.tool(annotations=WRITE)
    def update_mealplan_rule(
        item_id: str,
        day: str | None = None,
        entry_type: str | None = None,
        query_filter_string: str | None = None,
    ) -> dict[str, Any]:
        """Update a meal-plan rule. Fetches it first so omitted fields are kept."""

        def run() -> Any:
            current = mealie.request("GET", f"/api/households/mealplans/rules/{item_id}")
            if not isinstance(current, dict):
                raise ValueError("Meal plan rule was not an object")
            if entry_type is not None:
                _entry_type(entry_type)
            payload = {
                "id": current.get("id", item_id),
                "day": current.get("day") if day is None else day,
                "entryType": current.get("entryType") if entry_type is None else entry_type,
                "queryFilterString": current.get("queryFilterString")
                if query_filter_string is None
                else query_filter_string,
                "groupId": current.get("groupId"),
                "householdId": current.get("householdId"),
            }
            return mealie.request(
                "PUT", f"/api/households/mealplans/rules/{item_id}", json=drop_none(payload)
            )

        return call("update meal plan rule", run)

    @mcp.tool(annotations=DELETE)
    def delete_mealplan_rule(item_id: str) -> dict[str, Any]:
        """Delete a meal-plan rule."""
        return call(
            "delete meal plan rule",
            mealie.request,
            "DELETE",
            f"/api/households/mealplans/rules/{item_id}",
        )


def _entry_type(value: str) -> None:
    if value not in _ENTRY_TYPES:
        raise ValueError(f"entry_type must be one of {', '.join(sorted(_ENTRY_TYPES))}")
