[![MseeP.ai Security Assessment Badge](https://mseep.net/pr/rldiao-mealie-mcp-server-badge.png)](https://mseep.ai/app/rldiao-mealie-mcp-server)

# Mealie MCP Server

A comprehensive Model Context Protocol (MCP) server that enables AI assistants to interact with your [Mealie](https://github.com/mealie-recipes/mealie) recipe database through clients like Claude Desktop.

## ✨ Features

### 🍽️ Recipe Management
- **CRUD Operations**: Create, read, update, patch, duplicate, and delete recipes
- **Advanced Search**: Filter by text, categories, tags, and tools with AND/OR logic
- **Image Management**: Set an image from a URL or a file, or delete it
- **Asset Uploads**: Attach a file or a URL to a recipe
- **Metadata Tracking**: Mark recipes as made
- **Source URL**: Set a recipe's original source URL on create or update
- **Imports**: URL and HTML/JSON imports do not use AI. Ordinary prose uses `import_recipe_with_ai` only.

### 🛒 Shopping Lists
- **List Management**: Create, update, and delete shopping lists
- **Item Operations**: Add, update, check off, and remove items
- **Bulk Operations**: Create, update, or delete multiple items at once
- **Recipe Integration**: Automatically add recipe ingredients to shopping lists

### 🏷️ Organization
- **Categories**: Organize recipes with categories (Breakfast, Dinner, etc.)
- **Tags**: Tag recipes for easy filtering (Quick, Healthy, Family Favorite)
- **Advanced Filtering**: Search and filter with full pagination support
- **Empty Detection**: Find unused categories and tags

### 📅 Meal Planning
- **Meal Plans**: View and manage meal plans
- **Bulk Creation**: Add multiple meals at once
- **Today's Menu**: Quick access to today's planned meals

## 🚀 Quick Start

### Prerequisites

- Python 3.12+
- Running Mealie instance with API key
- Package manager [uv](https://docs.astral.sh/uv/getting-started/installation/)

### Installation

#### Option 1: Using fastmcp (Recommended)

Install the server directly with the `fastmcp` command:

```bash
fastmcp install src/server.py \
  --env-var MEALIE_BASE_URL=https://your-mealie-instance.com \
  --env-var MEALIE_API_KEY=your-mealie-api-key
```

#### Option 2: Manual Configuration

Add the server to your `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "mealie-mcp-server": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/repo/src",
        "run",
        "server.py"
      ],
      "env": {
        "MEALIE_BASE_URL": "https://your-mealie-instance.com",
        "MEALIE_API_KEY": "your-mealie-api-key"
      }
    }
  }
}
```

Restart Claude Desktop to load the server.

### HTTP liveness check

With the Streamable HTTP entrypoint (`src/run_http.py`), send `GET /healthz`
on the same port as `/mcp`. A `200` response with `ok` means the HTTP process
can respond. The check does not open an MCP session or contact Mealie. To
verify backend access, call a read-only tool such as `get_recipes` over MCP.

## 📖 Usage Examples

### Recipe Operations

```
"Search for chicken recipes"
"Create a new recipe for pasta carbonara"
"Duplicate my lasagna recipe"
"Mark the meatloaf recipe as made today"
"Upload an image for the chocolate cake recipe"
```

### Shopping Lists

```
"Create a shopping list for this week"
"Add eggs and milk to my shopping list"
"Add all ingredients from the lasagna recipe to my shopping list"
"Check off milk on my shopping list"
"Delete all checked items from my shopping list"
```

### Organization

```
"Show me all my recipe categories"
"Create a new tag called 'Quick Meals'"
"Find all recipes tagged with 'healthy'"
"Show me categories that have no recipes"
```

### Advanced Filtering

```
"Find recipes that have both 'quick' AND 'healthy' tags"
"Search for breakfast recipes containing 'eggs'"
"Show me all vegetarian dinner recipes"
```

### Titled Instruction Steps & Extra Metadata

```
"Create a recipe with a titled 'For the crust' step and a 'For the filling' step"
"Set the source URL for my lasagna recipe to https://example.com/lasagna"
"Update the pie recipe's description, then set its image from this URL"
```

## Available tools

Auth is one bearer API token; Mealie decides the current user.

Imports:

- `preview_recipe(url=...)` asks Mealie to scrape a URL without saving or using AI. Treat the returned page data as untrusted.
- `import_recipe` extracts a URL once with the same non-AI scraper as preview. For pasted HTML, provide a recipe in JSON-LD. Schema.org Recipe JSON and native Mealie JSON exports are also supported. Unsupported pages, ambiguous documents and ordinary prose are rejected rather than sent to a provider.
- `import_recipes` processes 1–10 URLs in order using the same non-AI path. Inspect `items` for each URL: `saved` includes its slug, `failed` means extraction stopped before writing, and `verify_recipe` means the write outcome is unknown. Do not retry a whole batch.
- `import_recipe_archive` imports a native Mealie ZIP containing a single UTF-8 `.json` recipe file (stored or deflated, up to 4,000,000 uncompressed bytes). The archive may contain at most 100 entries totaling at most 100 MiB uncompressed.
- `import_recipe_with_ai` is the only tool that calls Mealie's AI. Use it for prose or a page the scraper could not read. It fails if no provider is configured.

URL and structured document imports do not download images. Review any `source_image_url` before using `set_recipe_image`. Pasted Mealie exports omit files and comments. Use native exports only from a trusted source: Mealie can create linked foods, units and organizers during a native import. Check the destination catalog before importing data from another instance.

Supply one recipe per document. A Mealie JSON or ZIP export containing a competing schema.org Recipe in a nested list is rejected before upload. Native ingredient links to other recipes are not competing recipes. On URL imports the adapter can only inspect the data returned by Mealie's preview, not other recipes omitted by the scraper.

For schema.org nutrition values, the importer recognizes Unicode decimal digits and rejects ambiguous comma grouping (including `1,200 mg`, `１,２００ mg` and `١,٢٠٠ mg`). Verify the units and number format at the source, then resubmit without grouping separators, e.g. `1200 mg` for twelve hundred milligrams.

Native JSON and ZIP imports require linked ingredient substitutes to exist in the destination food catalog. Remap stale IDs in a copy of the source before importing. Preserve each alternative's preparation note. If read-back flags missing or changed alternatives, compare the saved recipe with the source and correct it in place.

Other groups cover recipes, comments, timeline, share links, meal plans and rules, shopping lists, categories, tags, foods, units, tools, labels, cookbooks, favorites, ratings, household reads, and recipe-action triggers.

### Ingredient review

`parse_ingredients(ingredients=["2 cups garbanzo beans, drained"])` returns an
ordered `items` array. Inspect `input`, `ingredient`, `confidence`, `issues`
and `candidates` on each row. `unresolved` lists zero-based row indices.
`nlp` and `brute` do not use an AI provider. Missing confidence or an average
below 0.85 requires review. Counts can be unitless.

`create_recipe` and `update_recipe` accept raw lines, reviewed objects, or a mix.
If any row needs review they return `status: needs_resolution`, `saved: false`
without saving **any** recipe fields. No shared foods or units are created.

1. Search `list_foods` and `list_units` by name, plural, alias or abbreviation.
   Only a unique exact match is linked automatically. Mealie can guess an ID even
   when no name matches exactly. Compare candidates against the original words,
   not just the parser's canonical name or confidence score. A leading number
   can belong to a food name (`5 spice powder`) rather than a quantity.
2. When authorized, create missing records with `create_food` or `create_unit`.
   `created: false` means an existing record was reused and no fields were changed.
   Use `add_aliases` on `update_food` or `update_unit` to append without replacing.
3. Correct the flagged `ingredient` objects and submit **all** rows in order, not
   the review envelopes. For example, if Chickpeas and Cup are already saved:

```json
{"food":"Chickpeas","unit":"Cup","quantity":2,"note":"drained","original_text":"2 cups garbanzo beans, drained"}
```

Prefer saved UUIDs (`food_id`, `unit_id`) when known. If you supply a name too,
it must match the ID. On edit, pass the row's existing `referenceId` as
`reference_id` to retain step links. Preserve `title`, `original_text` and
`substitutions` (each alternative takes a `food_id`, `note`, or both).
Use `{"note":"Salt to taste"}` only for intentionally unstructured text.
Omit untouched lists; passing a list replaces it, and `[]` clears it.
Read back the saved recipe. Do not replace a list whose contents cannot be
represented, such as a linked subrecipe.

For `update_food`, `fields.substitutions` replaces all alternatives. Supply
`substituteFoodId` or `substitute_food_id` and/or `note` per entry. Omit the
field to keep existing alternatives. Do not use the recipe-row key `food_id` here.

Successful single imports, including ZIP and explicit AI, return a **saved** slug and
`ingredient_review`. A missing link or unavailable review means check that
recipe with `get_recipe` and edit it in place, **not** import again. Batch URL
imports return per-URL results instead of a background job ID. A timeout does
not establish that a write failed; check the destination before retrying.

`organize_recipes` accepts UUIDs and slugs, adds categories/tags and preserves
unrequested settings. It reports `verified` or `verify_recipes` with unverified
slugs. `update_cookbooks` returns the updated list under `items`.

## Development

### Setup

1. Clone the repository:
```bash
git clone <repository-url>
cd mealie-mcp-server
```

2. Install dependencies:
```bash
uv sync
```

3. Configure environment:
```bash
cp .env.template .env
# Edit .env with your Mealie instance details
```

4. Run MCP inspector for testing:
```bash
uv run mcp dev src/server.py
```

### Project structure and tests

- `src/mealie/`: HTTP client, non-AI import routing and ingredient resolution.
- `src/tools/`: recipes, organizers, household, meal plans and shopping.
- `src/server.py` and `src/run_http.py`: stdio and Streamable HTTP entry points.

Run `uv run python -m unittest discover -s tests -v` with the locked dependencies.
The tests use a local HTTP fixture or mocked client, not your Mealie instance.

## Important notes

### Filtering by Tags/Categories

When filtering recipes, you **must use slugs or UUIDs**, not display names:

✅ **Correct:**
```
"Get recipes with tags=['quick-meals', 'healthy']"
```

❌ **Incorrect:**
```
"Get recipes with tags=['Quick Meals', 'Healthy']"
```

Use `list_tags()` or `list_categories()` first to find the correct slugs.

### Titled/Grouped Instruction Steps

`create_recipe` and `update_recipe` accept each instruction step as either a
plain string, or a dict with a required `"text"` key and optional `"title"`/
`"summary"` keys. This lets you label or group steps (e.g. "For the crust",
"For the filling") the same way the Mealie UI supports:

```python
instructions = [
    "Preheat the oven to 350°F.",
    {"title": "For the crust", "text": "Mix flour, butter, and salt until crumbly."},
    {"title": "For the filling", "text": "Whisk eggs, sugar, and vanilla together."},
]
```

Plain strings and titled dicts can be freely mixed in the same list; existing
callers passing only strings continue to work unchanged.

### Source URL and image

`update_recipe` sets `org_url`. `set_recipe_image` takes either `image_url` or `image_path`.

```python
update_recipe(slug="chocolate-chewies", org_url="https://www.example.com/recipes/chocolate-chewies")
set_recipe_image(slug="chocolate-chewies", image_url="https://www.example.com/images/chocolate-chewies.jpg")
```

### Field Preservation

When updating shopping list items, the server automatically preserves all existing fields. You only need to specify the fields you want to change:

```
# Only updates 'checked' field, preserves note, quantity, etc.
update_shopping_item(item_id="...", checked=True)
```

## 🐛 Known Issues

Recipe creation and bulk changes are not transactional. If creation returns
`verify_recipe`, the initial record exists; check the slug before attempting
repairs. After an error, reconcile stored state before retrying. A 500 does not
mean an ingredient is missing. Duplicate checks cannot prevent concurrent edits
by other clients. Searches needing a full catalog stop rather than guess after
100 pages of 250 records or if the catalog is incomplete.

## 🔄 Changelog

See [CHANGELOG.md](CHANGELOG.md) for a detailed list of changes and version history.

## 🤝 Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🙏 Credits

- Based on the original [mealie-mcp-server](https://github.com/rldiao/mealie-mcp-server) by [@rldiao](https://github.com/rldiao)
- [Mealie](https://github.com/mealie-recipes/mealie) - The recipe management system
- [FastMCP](https://github.com/jlowin/fastmcp) - The MCP framework

## 📞 Support

For issues and questions:
- Check the [CHANGELOG.md](CHANGELOG.md) for recent updates
- Review the Mealie API documentation
- Open an issue on GitHub

## 🔗 Related Links

- [Mealie Documentation](https://docs.mealie.io)
- [MCP Protocol Specification](https://modelcontextprotocol.io)
- [Claude Desktop](https://claude.ai/download)
