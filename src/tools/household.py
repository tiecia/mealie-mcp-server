"""Household, identity, cookbook, favorite, and recipe-action tools.

Personal tools resolve the token user with GET /api/users/self. The agent
never supplies a user id.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from mealie import MealieClient

from .common import DELETE, READ, WRITE, call, drop_none


def register_household_tools(mcp: FastMCP, mealie: MealieClient) -> None:
    @mcp.tool(annotations=READ)
    def get_current_user() -> dict[str, Any]:
        """Get the Mealie user that owns the API token."""
        return call("get current user", mealie.current_user)

    @mcp.tool(annotations=READ)
    def get_current_group() -> dict[str, Any]:
        """Get the group of the token user."""
        return call("get current group", mealie.request, "GET", "/api/groups/self")

    @mcp.tool(annotations=READ)
    def get_household() -> dict[str, Any]:
        """Get the household of the token user."""
        return call("get household", mealie.request, "GET", "/api/households/self")

    @mcp.tool(annotations=READ)
    def list_household_members() -> Any:
        """List members of the token user's household."""
        return call(
            "list household members", mealie.request, "GET", "/api/households/members"
        )

    @mcp.tool(annotations=READ)
    def get_household_preferences() -> dict[str, Any]:
        """Get the token user's household preferences."""
        return call(
            "get household preferences",
            mealie.request,
            "GET",
            "/api/households/preferences",
        )

    @mcp.tool(annotations=READ)
    def get_household_statistics() -> dict[str, Any]:
        """Get statistics for the token user's household."""
        return call(
            "get household statistics",
            mealie.request,
            "GET",
            "/api/households/statistics",
        )

    @mcp.tool(annotations=READ)
    def list_cookbooks(
        page: int | None = None,
        per_page: int | None = None,
        query_filter: str | None = None,
    ) -> Any:
        """List cookbooks."""
        return call(
            "list cookbooks",
            mealie.page,
            "/api/households/cookbooks",
            page=page,
            per_page=per_page,
            query_filter=query_filter,
        )

    @mcp.tool(annotations=READ)
    def get_cookbook(item_id: str) -> dict[str, Any]:
        """Get one cookbook."""
        return call(
            "get cookbook",
            mealie.request,
            "GET",
            f"/api/households/cookbooks/{item_id}",
        )

    @mcp.tool(annotations=WRITE)
    def create_cookbook(
        name: str,
        description: str | None = None,
        query_filter_string: str | None = None,
        public: bool | None = None,
        position: int | None = None,
    ) -> dict[str, Any]:
        """Create a cookbook."""
        return call(
            "create cookbook",
            mealie.request,
            "POST",
            "/api/households/cookbooks",
            json=drop_none(
                {
                    "name": name,
                    "description": description,
                    "queryFilterString": query_filter_string,
                    "public": public,
                    "position": position,
                }
            ),
        )

    @mcp.tool(annotations=WRITE)
    def update_cookbook(
        item_id: str,
        name: str | None = None,
        description: str | None = None,
        query_filter_string: str | None = None,
        public: bool | None = None,
        position: int | None = None,
    ) -> dict[str, Any]:
        """Update a cookbook. Fetches it first so omitted fields are kept."""

        def run() -> Any:
            current = mealie.request("GET", f"/api/households/cookbooks/{item_id}")
            if not isinstance(current, dict):
                raise TypeError("Cookbook was not an object")
            payload = {
                "id": current.get("id", item_id),
                "name": current.get("name") if name is None else name,
                "description": current.get("description")
                if description is None
                else description,
                "slug": current.get("slug"),
                "position": current.get("position") if position is None else position,
                "public": current.get("public") if public is None else public,
                "queryFilterString": current.get("queryFilterString")
                if query_filter_string is None
                else query_filter_string,
                "groupId": current.get("groupId"),
                "householdId": current.get("householdId"),
            }
            return mealie.request(
                "PUT", f"/api/households/cookbooks/{item_id}", json=drop_none(payload)
            )

        return call("update cookbook", run)

    @mcp.tool(annotations=WRITE)
    def update_cookbooks(cookbooks: list[dict[str, Any]]) -> dict[str, Any]:
        """Bulk-update full cookbook objects including IDs. Returns updated items."""
        items = call(
            "update cookbooks",
            mealie.request,
            "PUT",
            "/api/households/cookbooks",
            json=cookbooks,
        )
        return {"items": items}

    @mcp.tool(annotations=DELETE)
    def delete_cookbook(item_id: str) -> dict[str, Any]:
        """Delete a cookbook."""
        return call(
            "delete cookbook",
            mealie.request,
            "DELETE",
            f"/api/households/cookbooks/{item_id}",
        )

    @mcp.tool(annotations=READ)
    def list_favorites() -> Any:
        """List favorites for the token user."""
        return call(
            "list favorites", mealie.request, "GET", "/api/users/self/favorites"
        )

    @mcp.tool(annotations=WRITE)
    def add_favorite(slug: str) -> dict[str, Any]:
        """Add a recipe to the token user's favorites."""

        def run() -> Any:
            user_id = mealie.current_user()["id"]
            return mealie.request("POST", f"/api/users/{user_id}/favorites/{slug}")

        return call("add favorite", run)

    @mcp.tool(annotations=DELETE)
    def remove_favorite(slug: str) -> dict[str, Any]:
        """Remove a recipe from the token user's favorites."""

        def run() -> Any:
            user_id = mealie.current_user()["id"]
            return mealie.request("DELETE", f"/api/users/{user_id}/favorites/{slug}")

        return call("remove favorite", run)

    @mcp.tool(annotations=READ)
    def list_ratings() -> Any:
        """List ratings for the token user."""
        return call("list ratings", mealie.request, "GET", "/api/users/self/ratings")

    @mcp.tool(annotations=READ)
    def get_rating(recipe_id: str) -> dict[str, Any]:
        """Get the token user's rating for one recipe id."""
        return call(
            "get rating",
            mealie.request,
            "GET",
            f"/api/users/self/ratings/{recipe_id}",
        )

    @mcp.tool(annotations=WRITE)
    def set_rating(
        slug: str, rating: float, is_favorite: bool | None = None
    ) -> dict[str, Any]:
        """Set the token user's rating for a recipe slug."""

        def run() -> Any:
            user_id = mealie.current_user()["id"]
            return mealie.request(
                "POST",
                f"/api/users/{user_id}/ratings/{slug}",
                json=drop_none({"rating": rating, "isFavorite": is_favorite}),
            )

        return call("set rating", run)

    @mcp.tool(annotations=READ)
    def list_recipe_actions(
        page: int | None = None, per_page: int | None = None
    ) -> Any:
        """List household recipe actions."""
        return call(
            "list recipe actions",
            mealie.page,
            "/api/households/recipe-actions",
            page=page,
            per_page=per_page,
        )

    @mcp.tool(annotations=WRITE)
    def trigger_recipe_action(
        action_id: str, recipe_slug: str, recipe_scale: float | None = None
    ) -> dict[str, Any]:
        """Trigger one recipe action for one recipe."""
        return call(
            "trigger recipe action",
            mealie.request,
            "POST",
            f"/api/households/recipe-actions/{action_id}/trigger/{recipe_slug}",
            json=drop_none({"recipe_scale": recipe_scale}),
        )
