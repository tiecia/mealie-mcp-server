"""Original tool names and input schemas.

Ship still fingerprints these 44 tools. Wider tools keep separate names.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Union

from mcp.server.fastmcp import FastMCP

from mealie import MealieClient, MealieError
from mealie.client import read_upload

from .common import READ, call, drop_none
from .recipes import _slug, _steps


def register_legacy_tools(mcp: FastMCP, mealie: MealieClient) -> None:
    def run(action: str, function, *args, **kwargs):
        return call(action, function, *args, **kwargs)

    @mcp.tool(annotations=READ)
    def get_recipes(
        search: Optional[str] = None,
        page: Optional[int] = None,
        per_page: Optional[int] = None,
        categories: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        require_all_tags: Optional[bool] = None,
        require_all_categories: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """List recipe summaries. Filter values are slugs or ids, not display names."""
        return run(
            "list recipes",
            mealie.page,
            "/api/recipes",
            page=page,
            per_page=per_page,
            search=search,
            extra=drop_none(
                {
                    "categories": categories,
                    "tags": tags,
                    "requireAllTags": require_all_tags,
                    "requireAllCategories": require_all_categories,
                }
            ),
        )

    @mcp.tool()
    def get_recipe_count(search: Optional[str] = None) -> dict[str, int]:
        """Count recipes matching a search, without returning recipe details."""

        def count() -> dict[str, int]:
            result = mealie.page("/api/recipes", page=1, per_page=1, search=search)
            total = result.get("total") if isinstance(result, dict) else None
            if type(total) is not int or total < 0:
                raise ValueError("Recipe count was not a number")
            return {"count": total}

        return run("count recipes", count)

    @mcp.tool()
    def get_recipe_detailed(slug: str) -> Dict[str, Any]:
        """Get one recipe, including ingredients and instructions."""
        return run("get recipe", mealie.request, "GET", f"/api/recipes/{slug}")

    @mcp.tool()
    def get_recipe_concise(slug: str) -> Dict[str, Any]:
        """Get the fields needed to place a recipe on a meal plan."""

        def concise() -> Dict[str, Any]:
            recipe = mealie.request("GET", f"/api/recipes/{slug}")
            if not isinstance(recipe, dict):
                raise ValueError("Recipe was not an object")
            keep = {
                "name",
                "slug",
                "recipeServings",
                "recipeYieldQuantity",
                "recipeYield",
                "totalTime",
                "rating",
                "recipeIngredient",
                "lastMade",
            }
            return {key: recipe[key] for key in keep if recipe.get(key) is not None}

        return run("get recipe", concise)

    @mcp.tool()
    def create_recipe(
        name: str, ingredients: List[str], instructions: List[Union[str, Dict[str, str]]]
    ) -> Dict[str, Any]:
        """Create a recipe from a name, ingredient lines, and steps."""

        def create() -> Dict[str, Any]:
            created = mealie.request("POST", "/api/recipes", json={"name": name})
            slug = _slug(created)
            try:
                mealie.request(
                    "PATCH",
                    f"/api/recipes/{slug}",
                    json={
                        "recipeIngredient": [{"note": item} for item in ingredients],
                        "recipeInstructions": _steps(instructions),
                    },
                )
            except MealieError as exc:
                try:
                    mealie.request("DELETE", f"/api/recipes/{slug}")
                except MealieError:
                    raise ValueError(
                        f"Created {slug} but the field update failed and cleanup also failed"
                    ) from exc
                raise ValueError(
                    f"Recipe field update failed. The incomplete recipe {slug} was deleted."
                ) from exc
            recipe = mealie.request("GET", f"/api/recipes/{slug}")
            if not isinstance(recipe, dict):
                raise ValueError("Created recipe was not an object")
            return recipe

        return run("create recipe", create)

    @mcp.tool()
    def update_recipe(
        slug: str,
        ingredients: List[str],
        instructions: List[Union[str, Dict[str, str]]],
    ) -> Dict[str, Any]:
        """Replace a recipe's ingredients and instructions."""
        return run(
            "update recipe",
            mealie.request,
            "PATCH",
            f"/api/recipes/{slug}",
            json={
                "recipeIngredient": [{"note": item} for item in ingredients],
                "recipeInstructions": _steps(instructions),
            },
        )

    @mcp.tool()
    def patch_recipe(
        slug: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        recipe_yield: Optional[str] = None,
        total_time: Optional[str] = None,
        orgURL: Optional[str] = None,
        image_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update only the recipe fields that are provided."""

        def patch() -> Dict[str, Any]:
            payload = drop_none(
                {
                    "name": name,
                    "description": description,
                    "recipeYield": recipe_yield,
                    "totalTime": total_time,
                    "orgURL": orgURL,
                }
            )
            if not payload and image_url is None:
                raise ValueError("At least one field must be provided to update")
            result: Any = {}
            if payload:
                result = mealie.request("PATCH", f"/api/recipes/{slug}", json=payload)
            if image_url is not None:
                mealie.request("POST", f"/api/recipes/{slug}/image", json={"url": image_url})
                result = mealie.request("GET", f"/api/recipes/{slug}")
            if not isinstance(result, dict):
                raise ValueError("Updated recipe was not an object")
            return result

        return run("patch recipe", patch)

    @mcp.tool()
    def mark_recipe_last_made(slug: str) -> Dict[str, Any]:
        """Mark a recipe as made now."""
        made = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return run(
            "mark recipe made",
            mealie.request,
            "PATCH",
            f"/api/recipes/{slug}/last-made",
            json={"timestamp": made},
        )

    @mcp.tool()
    def set_recipe_image_from_url(slug: str, image_url: str) -> Dict[str, Any]:
        """Set a recipe image from a URL."""
        return run(
            "set recipe image",
            mealie.request,
            "POST",
            f"/api/recipes/{slug}/image",
            json={"url": image_url},
        )

    @mcp.tool()
    def upload_recipe_image_file(slug: str, image_path: str) -> Dict[str, Any]:
        """Upload a local image file as the recipe image."""

        def upload() -> Any:
            filename, content = read_upload(image_path)
            extension = filename.rsplit(".", 1)[-1] if "." in filename else "jpg"
            return mealie.request(
                "PUT",
                f"/api/recipes/{slug}/image",
                data={"extension": extension},
                files={"image": (filename, content, "application/octet-stream")},
            )

        return run("upload recipe image", upload)

    @mcp.tool()
    def upload_recipe_asset_file(slug: str, asset_path: str) -> Dict[str, Any]:
        """Upload a local file as a recipe asset."""

        def upload() -> Any:
            filename, content = read_upload(asset_path)
            extension = filename.rsplit(".", 1)[-1] if "." in filename else ""
            return mealie.request(
                "POST",
                f"/api/recipes/{slug}/assets",
                data={"name": filename, "icon": "mdi-file", "extension": extension},
                files={"file": (filename, content, "application/octet-stream")},
            )

        return run("upload recipe asset", upload)

    @mcp.tool()
    def get_categories(page: Optional[int] = None, per_page: Optional[int] = None) -> Dict[str, Any]:
        """List recipe categories."""
        return run("list categories", mealie.page, "/api/organizers/categories", page=page, per_page=per_page)

    @mcp.tool()
    def get_category(category_id: str) -> Dict[str, Any]:
        """Get one category by id."""
        return run("get category", mealie.request, "GET", f"/api/organizers/categories/{category_id}")

    @mcp.tool()
    def get_category_by_slug(category_slug: str) -> Dict[str, Any]:
        """Get one category by slug."""
        return run("get category", mealie.request, "GET", f"/api/organizers/categories/slug/{category_slug}")

    @mcp.tool()
    def get_empty_categories() -> List[Dict[str, Any]]:
        """List categories that are not used by a recipe."""
        return run("list empty categories", mealie.request, "GET", "/api/organizers/categories/empty")

    @mcp.tool()
    def create_category(name: str) -> Dict[str, Any]:
        """Create a category."""
        return run("create category", mealie.request, "POST", "/api/organizers/categories", json={"name": name})

    @mcp.tool()
    def update_category(category_id: str, name: Optional[str] = None) -> Dict[str, Any]:
        """Rename a category. Omitted fields are kept."""
        return run("update category", _rename, "/api/organizers/categories", category_id, name)

    @mcp.tool()
    def delete_category(category_id: str) -> Dict[str, Any]:
        """Delete a category."""
        return run("delete category", mealie.request, "DELETE", f"/api/organizers/categories/{category_id}")

    @mcp.tool()
    def get_tags(page: Optional[int] = None, per_page: Optional[int] = None) -> Dict[str, Any]:
        """List recipe tags."""
        return run("list tags", mealie.page, "/api/organizers/tags", page=page, per_page=per_page)

    @mcp.tool()
    def get_tag(tag_id: str) -> Dict[str, Any]:
        """Get one tag by id."""
        return run("get tag", mealie.request, "GET", f"/api/organizers/tags/{tag_id}")

    @mcp.tool()
    def get_tag_by_slug(tag_slug: str) -> Dict[str, Any]:
        """Get one tag by slug."""
        return run("get tag", mealie.request, "GET", f"/api/organizers/tags/slug/{tag_slug}")

    @mcp.tool()
    def get_empty_tags() -> List[Dict[str, Any]]:
        """List tags that are not used by a recipe."""
        return run("list empty tags", mealie.request, "GET", "/api/organizers/tags/empty")

    @mcp.tool()
    def create_tag(name: str) -> Dict[str, Any]:
        """Create a tag."""
        return run("create tag", mealie.request, "POST", "/api/organizers/tags", json={"name": name})

    @mcp.tool()
    def update_tag(tag_id: str, name: Optional[str] = None) -> Dict[str, Any]:
        """Rename a tag. Omitted fields are kept."""
        return run("update tag", _rename, "/api/organizers/tags", tag_id, name)

    @mcp.tool()
    def delete_tag(tag_id: str) -> Dict[str, Any]:
        """Delete a tag."""
        return run("delete tag", mealie.request, "DELETE", f"/api/organizers/tags/{tag_id}")

    @mcp.tool()
    def get_shopping_lists(page: Optional[int] = None, per_page: Optional[int] = None) -> Dict[str, Any]:
        """List shopping lists."""
        return run("list shopping lists", mealie.page, "/api/households/shopping/lists", page=page, per_page=per_page)

    @mcp.tool()
    def get_shopping_list_items(
        page: Optional[int] = None,
        per_page: Optional[int] = None,
        search: Optional[str] = None,
    ) -> Dict[str, Any]:
        """List shopping-list items."""
        return run(
            "list shopping items",
            mealie.page,
            "/api/households/shopping/items",
            page=page,
            per_page=per_page,
            search=search,
        )

    @mcp.tool()
    def get_shopping_list_item(item_id: str) -> Dict[str, Any]:
        """Get one shopping-list item."""
        return run("get shopping item", mealie.request, "GET", f"/api/households/shopping/items/{item_id}")

    @mcp.tool()
    def create_shopping_list_item(
        shopping_list_id: str,
        note: str,
        quantity: Optional[float] = None,
        unit_id: Optional[str] = None,
        food_id: Optional[str] = None,
        label_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Add one item to a shopping list."""
        return run(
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

    @mcp.tool()
    def create_shopping_list_items_bulk(items: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Create many shopping-list items."""
        return run("create shopping items", mealie.request, "POST", "/api/households/shopping/items/create-bulk", json=items)

    @mcp.tool()
    def update_shopping_list_item(
        item_id: str,
        note: Optional[str] = None,
        quantity: Optional[float] = None,
        checked: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Update a shopping-list item. Omitted fields are kept."""

        def update() -> Any:
            if note is None and quantity is None and checked is None:
                raise ValueError("At least one field is required")
            current = mealie.request("GET", f"/api/households/shopping/items/{item_id}")
            if not isinstance(current, dict):
                raise ValueError("Shopping item was not an object")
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
            payload.update(drop_none({"note": note, "quantity": quantity, "checked": checked}))
            return mealie.request("PUT", f"/api/households/shopping/items/{item_id}", json=payload)

        return run("update shopping item", update)

    @mcp.tool()
    def update_shopping_list_items_bulk(items: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Update many shopping-list items."""
        return run("update shopping items", mealie.request, "PUT", "/api/households/shopping/items", json=items)

    @mcp.tool()
    def delete_shopping_list_item(item_id: str) -> Dict[str, Any]:
        """Delete one shopping-list item."""
        return run("delete shopping item", mealie.request, "DELETE", f"/api/households/shopping/items/{item_id}")

    @mcp.tool()
    def delete_shopping_list_items_bulk(item_ids: List[str]) -> Dict[str, Any]:
        """Delete many shopping-list items."""
        return run(
            "delete shopping items",
            mealie.request,
            "DELETE",
            "/api/households/shopping/items",
            params={"ids": item_ids},
        )

    @mcp.tool()
    def add_recipe_to_shopping_list(
        list_id: str,
        recipe_id: str,
        recipe_increment_quantity: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Add one recipe's ingredients to a shopping list."""
        return run(
            "add recipe to shopping list",
            mealie.request,
            "POST",
            f"/api/households/shopping/lists/{list_id}/recipe/{recipe_id}",
            json=drop_none({"recipeIncrementQuantity": recipe_increment_quantity}),
        )

    @mcp.tool()
    def get_all_mealplans(
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        page: Optional[int] = None,
        per_page: Optional[int] = None,
    ) -> Dict[str, Any]:
        """List meal-plan entries."""
        return run(
            "list meal plans",
            mealie.page,
            "/api/households/mealplans",
            page=page,
            per_page=per_page,
            extra=drop_none({"start_date": start_date, "end_date": end_date}),
        )

    @mcp.tool()
    def create_mealplan(
        date: str,
        recipe_id: Optional[str] = None,
        title: Optional[str] = None,
        entry_type: str = "breakfast",
    ) -> Dict[str, Any]:
        """Create one meal-plan entry."""

        def create() -> Any:
            if not recipe_id and not title:
                raise ValueError("Either recipe_id or title must be provided")
            return mealie.request(
                "POST",
                "/api/households/mealplans",
                json=drop_none(
                    {
                        "date": date,
                        "entryType": entry_type,
                        "recipeId": recipe_id,
                        "title": title,
                    }
                ),
            )

        return run("create meal plan", create)

    @mcp.tool()
    def create_mealplan_bulk(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Create several meal-plan entries. Each entry uses date, recipe_id, title, and entry_type."""

        def create() -> Dict[str, Any]:
            created = []
            for index, entry in enumerate(entries):
                try:
                    created.append(
                        create_mealplan(
                            date=entry["date"],
                            recipe_id=entry.get("recipe_id"),
                            title=entry.get("title"),
                            entry_type=entry.get("entry_type", "breakfast"),
                        )
                    )
                except Exception as exc:
                    raise ValueError(
                        f"Created {len(created)} meal-plan entries before entry {index + 1} failed"
                    ) from exc
            return {"message": f"Successfully created {len(entries)} mealplan entries", "created": created}

        return run("create meal plans", create)

    def _rename(base: str, item_id: str, name: Optional[str]) -> Any:
        current = mealie.request("GET", f"{base}/{item_id}")
        if not isinstance(current, dict):
            raise ValueError("Organizer was not an object")
        payload = drop_none(
            {
                "id": current.get("id", item_id),
                "name": current.get("name") if name is None else name,
                "slug": current.get("slug"),
                "groupId": current.get("groupId"),
            }
        )
        return mealie.request("PUT", f"{base}/{item_id}", json=payload)
