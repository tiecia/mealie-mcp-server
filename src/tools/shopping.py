"""Shopping-list tools. userId on an update comes from the list, not the agent."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from mealie import MealieClient

from .common import DELETE, READ, WRITE, call, drop_none


def register_shopping_tools(mcp: FastMCP, mealie: MealieClient) -> None:
    @mcp.tool(annotations=READ)
    def list_shopping_lists(
        page: int | None = None,
        per_page: int | None = None,
        order_by: str | None = None,
        order_direction: str | None = None,
        query_filter: str | None = None,
    ) -> Any:
        """List shopping lists for the token user's household."""
        return call(
            "list shopping lists",
            mealie.page,
            "/api/households/shopping/lists",
            page=page,
            per_page=per_page,
            order_by=order_by,
            order_direction=order_direction,
            query_filter=query_filter,
        )

    @mcp.tool(annotations=READ)
    def get_shopping_list(list_id: str) -> dict[str, Any]:
        """Get one shopping list, including its items."""
        return call(
            "get shopping list",
            mealie.request,
            "GET",
            f"/api/households/shopping/lists/{list_id}",
        )

    @mcp.tool(annotations=WRITE)
    def create_shopping_list(name: str) -> dict[str, Any]:
        """Create a shopping list."""
        return call(
            "create shopping list",
            mealie.request,
            "POST",
            "/api/households/shopping/lists",
            json={"name": name},
        )

    @mcp.tool(annotations=WRITE)
    def update_shopping_list(
        list_id: str, name: str | None = None, extras: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Rename a shopping list or replace its extras. Other fields are kept."""

        def run() -> Any:
            current = mealie.request("GET", f"/api/households/shopping/lists/{list_id}")
            if not isinstance(current, dict):
                raise ValueError("Shopping list was not an object")
            items = []
            for item in current.get("listItems") or []:
                if not isinstance(item, dict):
                    continue
                items.append(
                    {
                        key: item[key]
                        for key in (
                            "id",
                            "shoppingListId",
                            "groupId",
                            "householdId",
                            "quantity",
                            "note",
                            "display",
                            "checked",
                            "position",
                            "foodId",
                            "labelId",
                            "unitId",
                            "extras",
                        )
                        if key in item
                    }
                )
            payload = {
                "id": current.get("id"),
                "groupId": current.get("groupId"),
                "userId": current.get("userId"),
                "name": current.get("name") if name is None else name,
                "extras": current.get("extras") if extras is None else extras,
                "listItems": items,
            }
            return mealie.request(
                "PUT", f"/api/households/shopping/lists/{list_id}", json=drop_none(payload)
            )

        return call("update shopping list", run)

    @mcp.tool(annotations=DELETE)
    def delete_shopping_list(list_id: str) -> dict[str, Any]:
        """Delete a shopping list."""
        return call(
            "delete shopping list",
            mealie.request,
            "DELETE",
            f"/api/households/shopping/lists/{list_id}",
        )

    @mcp.tool(annotations=WRITE)
    def update_shopping_list_labels(
        list_id: str, labels: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Replace a shopping list's label settings.

        Each label needs id, labelId, and optionally position. shoppingListId
        is filled from list_id.
        """

        def run() -> Any:
            payload = []
            for item in labels:
                if "id" not in item or "labelId" not in item:
                    raise ValueError("Each label setting needs id and labelId")
                payload.append(
                    {
                        "id": item["id"],
                        "labelId": item["labelId"],
                        "shoppingListId": list_id,
                        "position": item.get("position", 0),
                    }
                )
            return mealie.request(
                "PUT",
                f"/api/households/shopping/lists/{list_id}/label-settings",
                json=payload,
            )

        return call("update shopping list labels", run)

    @mcp.tool(annotations=WRITE, name="add_recipe_to_list")
    def add_recipe_to_shopping_list(
        list_id: str,
        recipe_id: str,
        recipe_increment_quantity: float = 1,
        recipe_ingredients: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Add one recipe's ingredients to a shopping list."""
        return call(
            "add recipe to shopping list",
            mealie.request,
            "POST",
            f"/api/households/shopping/lists/{list_id}/recipe/{recipe_id}",
            json=drop_none(
                {
                    "recipeIncrementQuantity": recipe_increment_quantity,
                    "recipeIngredients": recipe_ingredients,
                }
            ),
        )

    @mcp.tool(annotations=WRITE)
    def add_recipes_to_shopping_list(
        list_id: str, recipes: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Add several recipes to a shopping list in one call.

        Each entry needs recipeId, and may include recipeIncrementQuantity and
        recipeIngredients.
        """

        def run() -> Any:
            payload = []
            for item in recipes:
                if "recipeId" not in item:
                    raise ValueError("Each recipe needs recipeId")
                payload.append(item)
            return mealie.request(
                "POST",
                f"/api/households/shopping/lists/{list_id}/recipe",
                json=payload,
            )

        return call("add recipes to shopping list", run)

    @mcp.tool(annotations=WRITE)
    def remove_recipe_from_shopping_list(list_id: str, recipe_id: str) -> dict[str, Any]:
        """Remove a recipe's ingredients from a shopping list."""
        return call(
            "remove recipe from shopping list",
            mealie.request,
            "POST",
            f"/api/households/shopping/lists/{list_id}/recipe/{recipe_id}/delete",
        )

    @mcp.tool(annotations=READ)
    def list_shopping_items(
        page: int | None = None,
        per_page: int | None = None,
        order_by: str | None = None,
        order_direction: str | None = None,
        query_filter: str | None = None,
    ) -> Any:
        """List shopping-list items. Mealie has no search parameter on this route."""
        return call(
            "list shopping items",
            mealie.page,
            "/api/households/shopping/items",
            page=page,
            per_page=per_page,
            order_by=order_by,
            order_direction=order_direction,
            query_filter=query_filter,
        )

    @mcp.tool(annotations=READ)
    def get_shopping_item(item_id: str) -> dict[str, Any]:
        """Get one shopping-list item."""
        return call(
            "get shopping item",
            mealie.request,
            "GET",
            f"/api/households/shopping/items/{item_id}",
        )

    @mcp.tool(annotations=WRITE)
    def create_shopping_item(
        shopping_list_id: str,
        note: str,
        quantity: float = 1,
        unit_id: str | None = None,
        food_id: str | None = None,
        label_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a shopping-list item."""
        return call(
            "create shopping item",
            mealie.request,
            "POST",
            "/api/households/shopping/items",
            json=drop_none(
                {
                    "shoppingListId": shopping_list_id,
                    "note": note,
                    "quantity": quantity,
                    "unitId": unit_id,
                    "foodId": food_id,
                    "labelId": label_id,
                }
            ),
        )

    @mcp.tool(annotations=WRITE)
    def create_shopping_items(items: list[dict[str, Any]]) -> dict[str, Any]:
        """Create many shopping-list items. Each item uses Mealie's field names."""
        return call(
            "create shopping items",
            mealie.request,
            "POST",
            "/api/households/shopping/items/create-bulk",
            json=items,
        )

    @mcp.tool(annotations=WRITE)
    def update_shopping_item(
        item_id: str,
        note: str | None = None,
        quantity: float | None = None,
        checked: bool | None = None,
        food_id: str | None = None,
        unit_id: str | None = None,
        label_id: str | None = None,
        position: int | None = None,
        extras: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Update a shopping-list item. Fetches it first so omitted fields are kept."""

        def run() -> Any:
            current = mealie.request("GET", f"/api/households/shopping/items/{item_id}")
            if not isinstance(current, dict):
                raise ValueError("Shopping item was not an object")
            changes = drop_none(
                {
                    "note": note,
                    "quantity": quantity,
                    "checked": checked,
                    "foodId": food_id,
                    "unitId": unit_id,
                    "labelId": label_id,
                    "position": position,
                    "extras": extras,
                }
            )
            if not changes:
                raise ValueError("At least one field is required")
            payload = {
                key: current[key]
                for key in (
                    "id",
                    "shoppingListId",
                    "groupId",
                    "householdId",
                    "quantity",
                    "note",
                    "display",
                    "checked",
                    "position",
                    "foodId",
                    "labelId",
                    "unitId",
                    "extras",
                )
                if key in current
            }
            payload.update(changes)
            return mealie.request(
                "PUT", f"/api/households/shopping/items/{item_id}", json=payload
            )

        return call("update shopping item", run)

    @mcp.tool(annotations=WRITE)
    def update_shopping_items(items: list[dict[str, Any]]) -> dict[str, Any]:
        """Update many shopping-list items. Each item must include its id."""
        return call(
            "update shopping items",
            mealie.request,
            "PUT",
            "/api/households/shopping/items",
            json=items,
        )

    @mcp.tool(annotations=DELETE)
    def delete_shopping_item(item_id: str) -> dict[str, Any]:
        """Delete one shopping-list item."""
        return call(
            "delete shopping item",
            mealie.request,
            "DELETE",
            f"/api/households/shopping/items/{item_id}",
        )

    @mcp.tool(annotations=DELETE)
    def delete_shopping_items(item_ids: list[str]) -> dict[str, Any]:
        """Delete many shopping-list items."""
        return call(
            "delete shopping items",
            mealie.request,
            "DELETE",
            "/api/households/shopping/items",
            params={"ids": item_ids},
        )
