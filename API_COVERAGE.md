# API coverage

The registered MCP tools are the coverage. This is not a percentage of every Mealie route.

`import_recipe`, `import_recipes`, and `import_recipe_archive` do not call Mealie's AI. `import_recipe_with_ai` is the only tool that does. `parse_ingredients` accepts `nlp` or `brute`, not `openai`.

Auth is one long-lived bearer token in `MEALIE_API_KEY`. Mealie resolves the current user from that token. Personal tools call `GET /api/users/self` themselves. The agent cannot pass a user id.
