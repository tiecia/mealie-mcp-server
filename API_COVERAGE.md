# API coverage

The registered MCP tools are the coverage. This is not a percentage of every Mealie route.

`import_recipe`, `import_recipes`, and `import_recipe_archive` do not call Mealie's AI. `import_recipe_with_ai` is the only tool that does. `parse_ingredients` accepts `nlp` or `brute`, not `openai`.

In Mealie 3.31, the ordinary URL, bulk URL and HTML/JSON creation endpoints may fall back to a configured AI provider or transcription. A successful preview cannot guarantee that a second fetch will return the same content. The adapter uses non-AI preview for URL extraction, reads structured documents locally and saves via the native ZIP importer. This intentionally excludes HTML without usable recipe JSON-LD from pasted-document imports. Batch results are synchronous, not Mealie report IDs.

`preview_recipe` calls `POST /api/recipes/test-scrape-url` with `useOpenAI: false` and does not save. Single-recipe imports read back saved ingredients for review. Manual recipe writes resolve and validate food/unit references first. Food and unit searches include aliases; exact duplicate checks, appending aliases and multi-step verification are MCP behavior, not new Mealie routes.

`organize_recipes` resolves recipe UUIDs to slugs before Mealie bulk actions, preserves per-recipe setting values and reads back each target. The upstream endpoints are not atomic. See the [ingredient workflow](README.md#ingredient-review) for response and retry semantics.

Auth is one long-lived bearer token in `MEALIE_API_KEY`. Mealie resolves the current user from that token. Personal tools call `GET /api/users/self` themselves. The agent cannot pass a user id.
