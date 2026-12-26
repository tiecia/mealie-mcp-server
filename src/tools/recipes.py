"""Recipe tools. Only import_recipe_with_ai calls Mealie's model."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from mealie import MealieClient, MealieError, classify_import
from mealie.client import read_upload

from .common import DELETE, READ, WRITE, call, drop_none

_AI_PATH = "/api/recipes/create/ai"


def register_recipe_tools(mcp: FastMCP, mealie: MealieClient) -> None:
    @mcp.tool(annotations=READ, name="search_recipes")
    def get_recipes(
        search: str | None = None,
        page: int | None = None,
        per_page: int | None = None,
        categories: list[str] | None = None,
        tags: list[str] | None = None,
        tools: list[str] | None = None,
        foods: list[str] | None = None,
        households: list[str] | None = None,
        cookbook: str | None = None,
        require_all_categories: bool | None = None,
        require_all_tags: bool | None = None,
        require_all_tools: bool | None = None,
        require_all_foods: bool | None = None,
        order_by: str | None = None,
        order_direction: str | None = None,
        query_filter: str | None = None,
    ) -> dict[str, Any]:
        """Search recipes. Returns summaries and the total, not full recipes.

        Filter values for categories, tags, tools, and foods are slugs or ids,
        not display names. This is also available as search_recipes.
        """
        return call(
            "list recipes",
            mealie.page,
            "/api/recipes",
            page=page,
            per_page=per_page,
            search=search,
            order_by=order_by,
            order_direction=order_direction,
            query_filter=query_filter,
            extra=drop_none(
                {
                    "categories": categories,
                    "tags": tags,
                    "tools": tools,
                    "foods": foods,
                    "households": households,
                    "cookbook": cookbook,
                    "requireAllCategories": require_all_categories,
                    "requireAllTags": require_all_tags,
                    "requireAllTools": require_all_tools,
                    "requireAllFoods": require_all_foods,
                }
            ),
        )

    @mcp.tool(annotations=READ)
    def get_recipe(slug: str) -> dict[str, Any]:
        """Get one recipe, including ingredients, steps, tags, and nutrition."""
        return call("get recipe", mealie.request, "GET", f"/api/recipes/{slug}")

    @mcp.tool(annotations=WRITE)
    def import_recipe(
        url: str | None = None,
        text: str | None = None,
        include_tags: bool = True,
        include_categories: bool = True,
    ) -> dict[str, Any]:
        """Import a recipe without AI.

        A URL uses Mealie's site scraper. HTML, schema.org JSON, or a Mealie
        export uses the HTML/JSON importer. Ordinary prose is rejected. If the
        scraper cannot read a page, this stops. Call import_recipe_with_ai or
        create_recipe instead. This tool never calls /api/recipes/create/ai.
        """

        def run() -> dict[str, Any]:
            kind = classify_import(url, text)
            flags = {"includeTags": include_tags, "includeCategories": include_categories}
            if kind == "url":
                slug = mealie.request(
                    "POST", "/api/recipes/create/url", json={"url": url, **flags}
                )
            else:
                slug = mealie.request(
                    "POST",
                    "/api/recipes/create/html-or-json",
                    json={"data": text, "url": url, **flags},
                )
            return {"slug": _slug(slug), "importer": kind, "usedAi": False}

        return call("import recipe", run)

    @mcp.tool(annotations=WRITE)
    def import_recipes(urls: list[str]) -> dict[str, Any]:
        """Import many recipe URLs with the non-AI scraper. Returns a report id.

        This starts a background job. It does not call AI. The bulk route accepts
        URLs only; tag and category inclusion is decided by that scraper.
        """
        return call(
            "import recipes",
            mealie.request,
            "POST",
            "/api/recipes/create/url/bulk",
            json={"imports": [{"url": item} for item in urls]},
        )

    @mcp.tool(annotations=WRITE)
    def import_recipe_archive(archive_path: str) -> dict[str, Any]:
        """Import a Mealie ZIP export. Does not use AI."""

        def run() -> Any:
            name, content = read_upload(archive_path)
            return mealie.request(
                "POST",
                "/api/recipes/create/zip",
                files={"archive": (name, content, "application/zip")},
            )

        return call("import recipe archive", run)

    @mcp.tool(annotations=WRITE)
    def import_recipe_with_ai(
        text: str | None = None,
        url: str | None = None,
        image_paths: list[str] | None = None,
        translate_language: str | None = None,
        create_new_organizers: bool = False,
    ) -> dict[str, Any]:
        """Create a recipe with Mealie's configured AI provider.

        Use this for ordinary prose, a page the scraper could not read, or
        photos. It is the only tool that calls Mealie's AI. If no provider is
        configured, Mealie rejects the request and nothing is created.
        """

        def run() -> dict[str, Any]:
            if not text and not url and not image_paths:
                raise ValueError("Provide text, a URL, or at least one image")
            files = []
            for path in image_paths or []:
                name, content = read_upload(path)
                files.append(("images", (name, content, "application/octet-stream")))
            data = drop_none(
                {
                    "content": text,
                    "url": url,
                    "translateLanguage": translate_language,
                    "createNewOrganizers": "true" if create_new_organizers else "false",
                }
            )
            slug = mealie.request(
                "POST",
                _AI_PATH,
                data=data,
                files=files or None,
                timeout=180.0,
            )
            return {"slug": _slug(slug), "importer": "ai", "usedAi": True}

        return call("import recipe with AI", run)

    @mcp.tool(annotations=WRITE, name="create_recipe_full")
    def create_recipe(
        name: str,
        description: str | None = None,
        ingredients: list[str] | None = None,
        instructions: list[str | dict[str, str]] | None = None,
        recipe_yield: str | None = None,
        servings: float | None = None,
        total_time: str | None = None,
        prep_time: str | None = None,
        perform_time: str | None = None,
        org_url: str | None = None,
        categories: list[str] | None = None,
        tags: list[str] | None = None,
        tools: list[str] | None = None,
        notes: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Create a recipe from structured fields. Does not use AI.

        Ingredient lines are parsed with Mealie's non-AI parser. If parsing
        fails, they are stored as notes.
        """

        def run() -> dict[str, Any]:
            created = mealie.request("POST", "/api/recipes", json={"name": name})
            slug = _slug(created)
            patch = _recipe_patch(
                mealie,
                description=description,
                ingredients=_parsed_ingredients(mealie, ingredients),
                instructions=instructions,
                recipe_yield=recipe_yield,
                servings=servings,
                total_time=total_time,
                prep_time=prep_time,
                perform_time=perform_time,
                org_url=org_url,
                categories=categories,
                tags=tags,
                tools=tools,
                notes=notes,
            )
            if patch:
                try:
                    mealie.request("PATCH", f"/api/recipes/{slug}", json=patch)
                except MealieError as exc:
                    try:
                        mealie.request("DELETE", f"/api/recipes/{slug}")
                    except MealieError:
                        raise ValueError(
                            f"Created {slug} but the field update failed (HTTP {exc.status_code}) and cleanup also failed"
                        ) from exc
                    raise ValueError(
                        f"Recipe field update failed (HTTP {exc.status_code}). The incomplete recipe {slug} was deleted."
                    ) from exc
            return mealie.request("GET", f"/api/recipes/{slug}")

        return call("create recipe", run)

    @mcp.tool(annotations=WRITE, name="update_recipe_full")
    def update_recipe(
        slug: str,
        name: str | None = None,
        description: str | None = None,
        ingredients: list[str] | None = None,
        instructions: list[str | dict[str, str]] | None = None,
        recipe_yield: str | None = None,
        servings: float | None = None,
        total_time: str | None = None,
        prep_time: str | None = None,
        perform_time: str | None = None,
        org_url: str | None = None,
        categories: list[str] | None = None,
        tags: list[str] | None = None,
        tools: list[str] | None = None,
        notes: list[dict[str, str]] | None = None,
        nutrition: dict[str, Any] | None = None,
        rating: float | None = None,
        extras: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Update only the recipe fields you send. Omitted fields stay as they are.

        Sending ingredients or instructions replaces those lists. Ingredient
        lines are parsed without AI.
        """

        def run() -> dict[str, Any]:
            patch = _recipe_patch(
                mealie,
                name=name,
                description=description,
                ingredients=_parsed_ingredients(mealie, ingredients),
                instructions=instructions,
                recipe_yield=recipe_yield,
                servings=servings,
                total_time=total_time,
                prep_time=prep_time,
                perform_time=perform_time,
                org_url=org_url,
                categories=categories,
                tags=tags,
                tools=tools,
                notes=notes,
                nutrition=nutrition,
                rating=rating,
                extras=extras,
            )
            if not patch:
                raise ValueError("At least one field is required")
            return mealie.request("PATCH", f"/api/recipes/{slug}", json=patch)

        return call("update recipe", run)

    @mcp.tool(annotations=WRITE)
    def duplicate_recipe(slug: str, name: str | None = None) -> dict[str, Any]:
        """Copy a recipe. Optionally set the copy's name."""
        return call(
            "duplicate recipe",
            mealie.request,
            "POST",
            f"/api/recipes/{slug}/duplicate",
            json=drop_none({"name": name}),
        )

    @mcp.tool(annotations=DELETE)
    def delete_recipe(slug: str) -> dict[str, Any]:
        """Delete one recipe."""
        return call("delete recipe", mealie.request, "DELETE", f"/api/recipes/{slug}")

    @mcp.tool(annotations=WRITE)
    def set_recipe_image(
        slug: str, image_url: str | None = None, image_path: str | None = None
    ) -> dict[str, Any]:
        """Set a recipe image from a URL or a local file path. Provide one."""

        def run() -> Any:
            if bool(image_url) == bool(image_path):
                raise ValueError("Provide either image_url or image_path")
            if image_url:
                return mealie.request(
                    "POST", f"/api/recipes/{slug}/image", json={"url": image_url}
                )
            name, content = read_upload(image_path or "")
            extension = name.rsplit(".", 1)[-1] if "." in name else "jpg"
            return mealie.request(
                "PUT",
                f"/api/recipes/{slug}/image",
                data={"extension": extension},
                files={"image": (name, content, "application/octet-stream")},
            )

        return call("set recipe image", run)

    @mcp.tool(annotations=DELETE)
    def delete_recipe_image(slug: str) -> dict[str, Any]:
        """Remove a recipe's image."""
        return call(
            "delete recipe image", mealie.request, "DELETE", f"/api/recipes/{slug}/image"
        )

    @mcp.tool(annotations=WRITE)
    def add_recipe_asset(
        slug: str,
        asset_url: str | None = None,
        asset_path: str | None = None,
        name: str | None = None,
        icon: str = "mdi-file",
    ) -> dict[str, Any]:
        """Add a recipe asset from a URL or a local file. Provide one source."""

        def run() -> Any:
            if bool(asset_url) == bool(asset_path):
                raise ValueError("Provide either asset_url or asset_path")
            if asset_url:
                return mealie.request(
                    "POST", f"/api/recipes/{slug}/assets/url", json={"url": asset_url}
                )
            filename, content = read_upload(asset_path or "")
            extension = filename.rsplit(".", 1)[-1] if "." in filename else ""
            return mealie.request(
                "POST",
                f"/api/recipes/{slug}/assets",
                data={
                    "name": name or filename,
                    "icon": icon,
                    "extension": extension,
                },
                files={"file": (filename, content, "application/octet-stream")},
            )

        return call("add recipe asset", run)

    @mcp.tool(annotations=WRITE)
    def mark_recipe_made(slug: str, timestamp: str | None = None) -> dict[str, Any]:
        """Set a recipe's last-made time. Defaults to now, in UTC."""
        made = timestamp or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return call(
            "mark recipe made",
            mealie.request,
            "PATCH",
            f"/api/recipes/{slug}/last-made",
            json={"timestamp": made},
        )

    @mcp.tool(annotations=READ)
    def suggest_recipes(
        foods: list[str] | None = None,
        tools: list[str] | None = None,
        limit: int = 10,
        max_missing_foods: int = 5,
        max_missing_tools: int = 5,
        include_foods_on_hand: bool = True,
        include_tools_on_hand: bool = True,
        include_substitutions: bool = True,
        order_by: str | None = None,
        order_direction: str | None = None,
        query_filter: str | None = None,
    ) -> dict[str, Any]:
        """Suggest recipes from foods and tools on hand. This is a database match, not AI.

        Food and tool values are ids. On-hand items are the token user's household.
        """
        return call(
            "suggest recipes",
            mealie.request,
            "GET",
            "/api/recipes/suggestions",
            params=drop_none(
                {
                    "foods": foods,
                    "tools": tools,
                    "limit": limit,
                    "maxMissingFoods": max_missing_foods,
                    "maxMissingTools": max_missing_tools,
                    "includeFoodsOnHand": include_foods_on_hand,
                    "includeToolsOnHand": include_tools_on_hand,
                    "includeSubstitutions": include_substitutions,
                    "orderBy": order_by,
                    "orderDirection": order_direction,
                    "queryFilter": query_filter,
                }
            ),
        )

    @mcp.tool(annotations=READ)
    def parse_ingredients(
        ingredients: list[str], parser: str = "nlp"
    ) -> dict[str, Any]:
        """Split ingredient lines into quantity, unit, and food. Does not save a recipe.

        parser is nlp or brute. The openai parser is rejected so this never
        requires a Mealie model provider.
        """
        if parser not in {"nlp", "brute"}:
            raise ToolError("parser must be nlp or brute")
        return call(
            "parse ingredients",
            mealie.request,
            "POST",
            "/api/parser/ingredients",
            json={"parser": parser, "ingredients": ingredients},
        )

    @mcp.tool(annotations=WRITE)
    def organize_recipes(
        recipe_ids: list[str],
        categories: list[str] | None = None,
        tags: list[str] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Bulk-assign categories, tags, or settings. Does not delete recipes."""

        def run() -> dict[str, Any]:
            if not any([categories, tags, settings]):
                raise ValueError("Provide categories, tags, or settings")
            results: dict[str, Any] = {}
            if categories is not None:
                results["categories"] = mealie.request(
                    "POST",
                    "/api/recipes/bulk-actions/categorize",
                    json={
                        "recipes": recipe_ids,
                        "categories": _organizer_refs(mealie, "categories", categories),
                    },
                )
            if tags is not None:
                results["tags"] = mealie.request(
                    "POST",
                    "/api/recipes/bulk-actions/tag",
                    json={"recipes": recipe_ids, "tags": _organizer_refs(mealie, "tags", tags)},
                )
            if settings is not None:
                results["settings"] = mealie.request(
                    "POST",
                    "/api/recipes/bulk-actions/settings",
                    json={"recipes": recipe_ids, "settings": settings},
                )
            return results

        return call("organize recipes", run)

    @mcp.tool(annotations=READ)
    def list_recipe_comments(slug: str) -> Any:
        """List comments on one recipe."""
        return call(
            "list recipe comments",
            mealie.request,
            "GET",
            f"/api/recipes/{slug}/comments",
        )

    @mcp.tool(annotations=WRITE)
    def create_recipe_comment(recipe_id: str, text: str) -> dict[str, Any]:
        """Add a comment to a recipe. recipe_id is the recipe UUID."""
        return call(
            "create recipe comment",
            mealie.request,
            "POST",
            "/api/comments",
            json={"recipeId": recipe_id, "text": text},
        )

    @mcp.tool(annotations=READ)
    def get_recipe_comment(comment_id: str) -> dict[str, Any]:
        """Get one comment."""
        return call(
            "get recipe comment", mealie.request, "GET", f"/api/comments/{comment_id}"
        )

    @mcp.tool(annotations=WRITE)
    def update_recipe_comment(comment_id: str, text: str) -> dict[str, Any]:
        """Replace a comment's text."""
        return call(
            "update recipe comment",
            mealie.request,
            "PUT",
            f"/api/comments/{comment_id}",
            json={"id": comment_id, "text": text},
        )

    @mcp.tool(annotations=DELETE)
    def delete_recipe_comment(comment_id: str) -> dict[str, Any]:
        """Delete a comment."""
        return call(
            "delete recipe comment",
            mealie.request,
            "DELETE",
            f"/api/comments/{comment_id}",
        )

    @mcp.tool(annotations=READ)
    def list_timeline_events(
        page: int | None = None,
        per_page: int | None = None,
        query_filter: str | None = None,
    ) -> Any:
        """List recipe timeline events. Use query_filter to limit them to one recipe."""
        return call(
            "list timeline events",
            mealie.page,
            "/api/recipes/timeline/events",
            page=page,
            per_page=per_page,
            query_filter=query_filter,
        )

    @mcp.tool(annotations=WRITE)
    def create_timeline_event(
        recipe_id: str,
        subject: str,
        event_type: str = "info",
        event_message: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        """Add a timeline event. event_type is info, comment, or system."""
        if event_type not in {"info", "comment", "system"}:
            raise ToolError("event_type must be info, comment, or system")
        return call(
            "create timeline event",
            mealie.request,
            "POST",
            "/api/recipes/timeline/events",
            json=drop_none(
                {
                    "recipeId": recipe_id,
                    "subject": subject,
                    "eventType": event_type,
                    "eventMessage": event_message,
                    "timestamp": timestamp,
                }
            ),
        )

    @mcp.tool(annotations=READ)
    def get_timeline_event(event_id: str) -> dict[str, Any]:
        """Get one timeline event."""
        return call(
            "get timeline event",
            mealie.request,
            "GET",
            f"/api/recipes/timeline/events/{event_id}",
        )

    @mcp.tool(annotations=WRITE)
    def update_timeline_event(
        event_id: str,
        subject: str,
        event_message: str | None = None,
        image_path: str | None = None,
    ) -> dict[str, Any]:
        """Update a timeline event. Optionally replace its image from a file."""

        def run() -> Any:
            updated = mealie.request(
                "PUT",
                f"/api/recipes/timeline/events/{event_id}",
                json=drop_none({"subject": subject, "eventMessage": event_message}),
            )
            if image_path:
                name, content = read_upload(image_path)
                extension = name.rsplit(".", 1)[-1] if "." in name else "jpg"
                mealie.request(
                    "PUT",
                    f"/api/recipes/timeline/events/{event_id}/image",
                    data={"extension": extension},
                    files={"image": (name, content, "application/octet-stream")},
                )
            return updated

        return call("update timeline event", run)

    @mcp.tool(annotations=DELETE)
    def delete_timeline_event(event_id: str) -> dict[str, Any]:
        """Delete a timeline event."""
        return call(
            "delete timeline event",
            mealie.request,
            "DELETE",
            f"/api/recipes/timeline/events/{event_id}",
        )

    @mcp.tool(annotations=READ)
    def list_shared_recipes(recipe_id: str | None = None) -> Any:
        """List recipe share links, optionally for one recipe id."""
        return call(
            "list shared recipes",
            mealie.request,
            "GET",
            "/api/shared/recipes",
            params=drop_none({"recipe_id": recipe_id}),
        )

    @mcp.tool(annotations=WRITE)
    def create_shared_recipe(
        recipe_id: str, expires_at: str | None = None
    ) -> dict[str, Any]:
        """Create a share link for a recipe."""
        return call(
            "create shared recipe",
            mealie.request,
            "POST",
            "/api/shared/recipes",
            json=drop_none({"recipeId": recipe_id, "expiresAt": expires_at}),
        )

    @mcp.tool(annotations=READ)
    def get_shared_recipe(share_id: str) -> dict[str, Any]:
        """Get one share link."""
        return call(
            "get shared recipe",
            mealie.request,
            "GET",
            f"/api/shared/recipes/{share_id}",
        )

    @mcp.tool(annotations=DELETE)
    def delete_shared_recipe(share_id: str) -> dict[str, Any]:
        """Delete a share link."""
        return call(
            "delete shared recipe",
            mealie.request,
            "DELETE",
            f"/api/shared/recipes/{share_id}",
        )


def _slug(created: Any) -> str:
    if isinstance(created, str) and created:
        return created
    if isinstance(created, dict):
        slug = created.get("slug")
        if isinstance(slug, str) and slug:
            return slug
    raise ValueError("Mealie did not return a recipe slug")


def _parsed_ingredients(
    mealie: MealieClient, ingredients: list[str] | None
) -> list[dict[str, Any]] | None:
    if ingredients is None:
        return None
    try:
        parsed = mealie.request(
            "POST",
            "/api/parser/ingredients",
            json={"parser": "nlp", "ingredients": ingredients},
        )
    except Exception:
        return [{"note": line} for line in ingredients]
    if not isinstance(parsed, list):
        return [{"note": line} for line in ingredients]
    rows = []
    for line, item in zip(ingredients, parsed):
        ingredient = item.get("ingredient") if isinstance(item, dict) else None
        rows.append(ingredient if isinstance(ingredient, dict) else {"note": line})
    if len(rows) != len(ingredients):
        return [{"note": line} for line in ingredients]
    return rows


def _steps(instructions: list[str | dict[str, str]] | None) -> list[dict[str, Any]] | None:
    if instructions is None:
        return None
    steps = []
    for item in instructions:
        if isinstance(item, str):
            steps.append({"text": item})
            continue
        if "text" not in item:
            raise ValueError("Each instruction object needs text")
        steps.append(
            drop_none(
                {"text": item["text"], "title": item.get("title"), "summary": item.get("summary")}
            )
        )
    return steps


def _recipe_patch(mealie: MealieClient, **fields: Any) -> dict[str, Any]:
    ingredients = fields.pop("ingredients")
    instructions = fields.pop("instructions")
    mapped = {
        "name": fields["name"] if "name" in fields else None,
        "description": fields.get("description"),
        "recipeYield": fields.get("recipe_yield"),
        "recipeServings": fields.get("servings"),
        "totalTime": fields.get("total_time"),
        "prepTime": fields.get("prep_time"),
        "performTime": fields.get("perform_time"),
        "orgURL": fields.get("org_url"),
        "recipeCategory": _organizer_refs(mealie, "categories", fields.get("categories")),
        "tags": _organizer_refs(mealie, "tags", fields.get("tags")),
        "tools": _organizer_refs(mealie, "tools", fields.get("tools")),
        "notes": _notes(fields.get("notes")),
        "nutrition": fields.get("nutrition"),
        "rating": fields.get("rating"),
        "extras": fields.get("extras"),
        "recipeIngredient": ingredients,
        "recipeInstructions": _steps(instructions),
    }
    return drop_none(mapped)


def _notes(notes: list[dict[str, str]] | None) -> list[dict[str, str]] | None:
    if notes is None:
        return None
    rows = []
    for note in notes:
        text = note.get("text")
        if not text:
            raise ValueError("Each note needs text")
        rows.append({"title": note.get("title") or text[:80], "text": text})
    return rows


def _organizer_refs(
    mealie: MealieClient, kind: str, values: list[str | dict[str, Any]] | None
) -> list[dict[str, Any]] | None:
    if values is None:
        return None
    bases = {
        "categories": "/api/organizers/categories",
        "tags": "/api/organizers/tags",
        "tools": "/api/organizers/tools",
    }
    rows = []
    for value in values:
        if isinstance(value, dict):
            if not value.get("name"):
                raise ValueError(f"Each {kind[:-1]} object needs a name")
            rows.append(value)
            continue
        path = bases[kind]
        item = (
            mealie.request("GET", f"{path}/{value}")
            if _is_uuid(value)
            else mealie.request("GET", f"{path}/slug/{value}")
        )
        if not isinstance(item, dict) or not item.get("name"):
            raise ValueError(f"Unknown {kind[:-1]}: {value}")
        rows.append(drop_none({"id": item.get("id"), "name": item["name"], "slug": item.get("slug")}))
    return rows


def _is_uuid(value: str) -> bool:
    return len(value) == 36 and value.count("-") == 4
