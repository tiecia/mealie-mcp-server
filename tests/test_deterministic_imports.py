"""Exercise the public tools and the actual multipart payload, without a provider."""

import json
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, call
from uuid import uuid4
from zipfile import ZipFile

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mealie import MealieClient, MealieError
from tools.recipes import register_recipe_tools

URL = "https://example.org/soup"
SCRAPE = "/api/recipes/test-scrape-url"
SAVE = "/api/recipes/create/zip"
RECIPE = {"@type": "Recipe", "name": "Soup", "recipeIngredient": ["1 onion"]}


class DeterministicImportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        client = Mock(spec=MealieClient)
        self.request = client.request
        self.server = FastMCP("test")
        register_recipe_tools(self.server, client)

    async def tool(self, name="import_recipe", **params):
        result = await self.server.call_tool(name, params)
        return result[1] if isinstance(result, tuple) else json.loads(result[0].text)

    def draft(self, index=0):
        post = self.request.call_args_list[index]
        self.assertEqual(post.args, ("POST", SAVE))
        self.assertEqual(list(post.kwargs), ["files"])
        self.assertEqual(list(post.kwargs["files"]), ["archive"])
        name, payload, mime = post.kwargs["files"]["archive"]
        self.assertEqual((name, mime), ("recipe.zip", "application/zip"))
        with ZipFile(BytesIO(payload)) as archive:
            self.assertEqual(archive.namelist(), ["recipe.json"])
            return json.loads(archive.read("recipe.json"))

    async def test_url_saves_only_the_single_non_ai_scrape(self):
        image = "https://img.example.org/soup.jpg"
        schema = {
            **RECIPE,
            "url": "https://example.org/other",
            "image": [{"@type": "ImageObject", "url": image}],
            "recipeIngredient": ["1 onion", "½ cup water", "1 onion"],
            "recipeInstructions": [{"@type": "HowToStep", "text": "Simmer."}],
            "tags": [{"name": "not trusted"}],
            "settings": {"public": True},
        }

        def respond(method, path, **kwargs):
            if path == SCRAPE:
                return schema
            if method == "GET":
                raise MealieError(503)
            return "soup-2"

        self.request.side_effect = respond
        result = await self.tool(url=URL)
        self.assertEqual(self.request.call_count, 3)
        self.assertEqual(
            self.request.call_args_list[0],
            call("POST", SCRAPE, json={"url": URL, "useOpenAI": False}),
        )
        draft = self.draft(1)
        self.assertEqual(draft["name"], "Soup")
        self.assertEqual(draft["orgURL"], URL)
        self.assertEqual(
            draft["recipeIngredient"],
            [{"originalText": s, "note": s} for s in schema["recipeIngredient"]],
        )
        self.assertEqual(draft["recipeInstructions"], [{"text": "Simmer."}])
        self.assertFalse(set(draft) & {"@type", "settings", "image", "url"})
        self.assertFalse(draft.get("tags"))
        self.assertEqual(self.request.call_args, call("GET", "/api/recipes/soup-2"))
        self.assertEqual(result["source_image_url"], image)
        self.assertEqual(result["slug"], "soup-2")
        self.assertEqual(result["importer"], "url")
        self.assertTrue(result["saved"])
        self.assertFalse(result["usedAi"])
        self.assertEqual(result["ingredient_review"]["status"], "unavailable")

    async def test_failed_or_incomplete_scrape_never_falls_back(self):
        for response in (
            MealieError(408),
            "recipe_scrapers was unable to scrape this URL",
            {},
            {"@type": "Recipe", "name": "Empty"},
            {"name": "Loose", "recipeIngredient": ["one"]},
            {"name": "Export", "slug": "a", "recipeIngredient": [{"note": "one"}]},
        ):
            with self.subTest(response=response):
                self.request.reset_mock()
                self.request.side_effect = [response]
                with self.assertRaises(ToolError):
                    await self.tool(url=URL)
                self.request.assert_called_once_with(
                    "POST", SCRAPE, json={"url": URL, "useOpenAI": False}
                )

    async def test_bad_urls_never_reach_mealie(self):
        for url in ("ftp://example.org", "https://user@example.org", "http://"):
            with self.assertRaises(ToolError):
                await self.tool(url=url)
        self.request.assert_not_called()

    async def test_typed_schema_fields_and_sections(self):
        doc = {
            **RECIPE,
            "description": "A simple &amp; quick soup",
            "mainEntityOfPage": {"@id": URL},
            "author": [{"@type": "Person", "name": "Chef"}],
            "recipeCuisine": "French",
            "keywords": "Quick, supper, Quick",
            "recipeCategory": ["Dinner", "Soup"],
            "recipeYield": ["4 servings", "2 bowls"],
            "totalTime": "PT1H5M30S",
            "prepTime": 5,
            "cookTime": "PT1H",
            "nutrition": {
                "@type": "NutritionInformation",
                "calories": 130,
                "proteinContent": "3 g",
                "sodiumContent": "0.3 g",
                "servingSize": "1 cup",
            },
            "notes": [{"title": "Storage", "text": "Keep cold."}],
            "recipeInstructions": [
                "Rinse.",
                {
                    "@type": "HowToSection",
                    "name": "Soup",
                    "itemListElement": [
                        {
                            "@type": "HowToStep",
                            "name": "Sauté",
                            "text": "Soften onions.",
                            "duration": "PT3M",
                        },
                        "Simmer.",
                    ],
                },
                {"@type": "HowToSection", "name": "Finish", "item": {"text": "Serve."}},
            ],
        }
        self.request.side_effect = ["soup", {"recipeIngredient": []}]
        await self.tool(text=doc)
        draft = self.draft()
        self.assertEqual(draft.get("orgURL"), URL)
        self.assertEqual(draft["description"], "A simple & quick soup")
        self.assertEqual(draft["recipeServings"], 4)
        self.assertEqual(draft["recipeYieldQuantity"], 2)
        self.assertEqual(draft["recipeYield"], "bowls")
        self.assertEqual(draft["totalTimeSeconds"], 3930)
        self.assertEqual(draft["prepTimeSeconds"], 300)
        self.assertEqual(draft["performTimeSeconds"], 3600)
        self.assertEqual(draft["tags"], [{"name": "Quick"}, {"name": "supper"}])
        self.assertEqual(
            draft["recipeCategory"], [{"name": "Dinner"}, {"name": "Soup"}]
        )
        self.assertEqual(draft["notes"], doc["notes"])
        self.assertEqual(
            draft["nutrition"],
            {"calories": "130", "proteinContent": "3", "sodiumContent": "300"},
        )
        self.assertEqual(draft["extras"]["servingSize"], "1 cup")
        self.assertEqual(draft["extras"]["author"], "Chef")
        self.assertEqual(draft["extras"]["recipeCuisine"], "French")
        self.assertEqual(
            draft["recipeInstructions"],
            [
                {"text": "Rinse."},
                {
                    "title": "Soup",
                    "summary": "Sauté",
                    "text": "Soften onions.",
                    "durationSeconds": 180,
                },
                {"text": "Simmer."},
                {"title": "Finish", "text": "Serve."},
            ],
        )

    async def test_url_flags_text_time_and_single_yield(self):
        self.request.side_effect = [
            {
                **RECIPE,
                "keywords": ["Vegan"],
                "recipeCategory": "Lunch, Dinner",
                "prepTime": "overnight",
                "recipeYield": 4,
                "image": "data:image/png;base64,abc",
            },
            "soup",
            {"recipeIngredient": []},
        ]
        result = await self.tool(url=URL, include_tags=False)
        draft = self.draft(1)
        self.assertEqual(
            draft.get("recipeCategory"), [{"name": "Lunch"}, {"name": "Dinner"}]
        )
        self.assertFalse(draft.get("tags"))
        self.assertEqual(draft["recipeServings"], 4)
        self.assertEqual(draft["prepTime"], "overnight")
        self.assertNotIn("source_image_url", result)
        self.assertNotIn("image", draft)

    async def test_scraper_schema_aliases_are_not_dropped(self):
        self.request.side_effect = [
            {
                "@type": "Recipe",
                "name": "Soup",
                "ingredients": [
                    "1 onion",
                    {
                        "@type": "PropertyValue",
                        "value": 2,
                        "unitText": "cups",
                        "name": "water",
                    },
                ],
                "RecipeInstructions": [["Slice."], [{"text": "Simmer."}]],
                "yield": "2 servings",
            },
            "soup",
            {"recipeIngredient": []},
        ]
        await self.tool(url=URL)
        draft = self.draft(1)
        self.assertEqual(
            [row["note"] for row in draft["recipeIngredient"]],
            ["1 onion", "2 cups water"],
        )
        self.assertEqual(
            draft["recipeInstructions"], [{"text": "Slice."}, {"text": "Simmer."}]
        )
        self.assertEqual(draft["recipeServings"], 2)

    async def test_only_explicit_ai_uses_provider_path(self):
        self.request.side_effect = ["soup", {"recipeIngredient": []}]
        result = await self.tool("import_recipe_with_ai", text="Slice the onions.")
        self.assertTrue(result["usedAi"])
        self.assertEqual(result["importer"], "ai")
        self.assertEqual(
            [c.args for c in self.request.call_args_list],
            [("POST", "/api/recipes/create/ai"), ("GET", "/api/recipes/soup")],
        )

    async def test_malformed_or_lossy_schema_never_writes(self):
        self.request.return_value = "unexpected"
        for changes in (
            {"nutrition": ["invalid"]},
            {"recipeIngredient": ["1 onion", {}]},
            {
                "recipeInstructions": [
                    "Slice.",
                    {"@type": "HowToSection", "name": "Finish"},
                ]
            },
            {"recipeInstructions": [{"text": "Cook.", "itemListElement": ["Bake."]}]},
            {"recipeInstructions": [{"text": "Cook."}, False]},
            {"recipeYield": True},
            {"cookTime": {}},
            {"recipeCategory": [{"unknown": "Dinner"}]},
            {"ingredients": ["tomatoes"]},
            {"recipe_ingredient": [{"note": "discarded"}]},
            {"recipeIngredient": ["&nbsp;"]},
            {"recipeInstructions": [{"@type": "Article", "text": "not a step"}]},
            {"name": "  "},
            {"recipeIngredient": []},
            {"recipeIngredient": ["  "]},
        ):
            with self.subTest(changes=changes), self.assertRaises(ToolError):
                await self.tool(text={**RECIPE, **changes})
        self.request.assert_not_called()

    async def test_html_json_ld_or_array_graph_are_local_and_unambiguous(self):
        recipe = {
            **RECIPE,
            "@type": ["Thing", "https://schema.org/Recipe"],
            "url": URL,
            "recipeCategory": "Hidden",
            "keywords": ["Quick"],
            "image": {"contentUrl": "https://images.example.org/soup.jpg"},
        }
        graph = {
            "@context": "https://schema.org",
            "@graph": [{"@type": "Person"}, recipe],
        }
        html = f"""<!DOCTYPE html><html><head>
            <script type="application/json">{json.dumps(RECIPE)}</script>
            <script type="application/ld+json">{{"@type":"WebSite"}}</script>
            <SCRIPT TYPE="Application/LD+JSON; charset=UTF-8">{json.dumps(graph)}</SCRIPT>
            </head></html>"""
        for text in (html, graph, [graph], json.dumps([recipe])):
            self.request.reset_mock()
            self.request.side_effect = ["soup", {"recipeIngredient": []}]
            result = await self.tool(
                text=text, url=URL + "-paste", include_categories=False
            )
            self.assertEqual(self.request.call_count, 2)
            draft = self.draft()
            self.assertEqual(draft["orgURL"], URL + "-paste")
            self.assertFalse(draft.get("recipeCategory"))
            self.assertEqual(draft["tags"], [{"name": "Quick"}])
            self.assertEqual(result["source_image_url"], recipe["image"]["contentUrl"])
            self.assertEqual(result["importer"], "html")
            self.assertFalse(result["usedAi"])

    async def test_supplied_document_never_scrapes_or_guesses(self):
        script = f'<script type="application/ld+json">{json.dumps(RECIPE)}</script>'
        for text in (
            [],
            {},
            "{",
            "[invalid",
            "<html>plain text</html>",
            f'<script type="application/json">{json.dumps(RECIPE)}</script>',
            script * 2,
            script + '<script type="application/ld+json">{bad}</script>',
            script + '<script type="application/ld+json">',
            [RECIPE, RECIPE],
            {"@graph": [RECIPE, {**RECIPE, "name": "Other"}]},
            {**RECIPE, "@graph": [RECIPE]},
            {**RECIPE, "@type": "RecipeBook"},
            {**RECIPE, "@type": "https://not.example/Recipe"},
            {**RECIPE, "@context": "https://not.example"},
            {"@context": "https://not.example", "@graph": [RECIPE]},
            {**RECIPE, "recipeYield": float("inf")},
        ):
            with self.subTest(text=text), self.assertRaises(ToolError):
                await self.tool(text=text, url=URL)
        self.assertEqual(self.request.call_count, 0)

    async def test_batch_keeps_order_and_distinguishes_possible_writes(self):
        urls = [f"{URL}/{i}" for i in range(7)]
        self.request.side_effect = [
            RECIPE,
            "soup",
            {"recipeIngredient": [{"originalText": "1 onion"}]},
            "no schema",
            RECIPE,
            MealieError(0),
            MealieError(500),
            RECIPE,
            {"success": True},
            RECIPE,
            MealieError(500),
            RECIPE,
            {"slug": "soup-2"},
            MealieError(503),
        ]
        result = await self.tool("import_recipes", urls=urls)
        self.assertEqual(set(result), {"items", "usedAi"})
        self.assertFalse(result["usedAi"])
        items = result["items"]
        self.assertEqual([item["url"] for item in items], urls)
        self.assertEqual(
            [(item["status"], item["saved"]) for item in items],
            [
                ("saved", True),
                ("failed", False),
                ("verify_recipe", None),
                ("failed", False),
                ("verify_recipe", None),
                ("verify_recipe", None),
                ("saved", True),
            ],
        )
        self.assertEqual(items[0]["ingredient_review"]["status"], "needs_resolution")
        self.assertEqual(items[-1]["ingredient_review"]["status"], "unavailable")
        self.assertEqual(items[-1]["slug"], "soup-2")
        self.assertEqual(
            [item.get("http_status") for item in items[2:6]], [0, 500, None, 500]
        )
        self.assertEqual(
            [c.args[1] for c in self.request.call_args_list],
            [
                SCRAPE,
                SAVE,
                "/api/recipes/soup",
                SCRAPE,
                SCRAPE,
                SAVE,
                SCRAPE,
                SCRAPE,
                SAVE,
                SCRAPE,
                SAVE,
                SCRAPE,
                SAVE,
                "/api/recipes/soup-2",
            ],
        )
        self.assertEqual(
            [
                c.kwargs["json"]
                for c in self.request.call_args_list
                if c.args[1] == SCRAPE
            ],
            [{"url": url, "useOpenAI": False} for url in urls],
        )
        self.assertEqual(self.draft(1)["orgURL"], urls[0])
        self.assertEqual(self.draft(-2)["orgURL"], urls[-1])

    async def test_native_export_keeps_ingredient_links_and_notes(self):
        reference = str(uuid4())
        export = {
            "name": "Soup",
            "slug": "soup",
            "groupId": str(uuid4()),
            "recipeIngredient": [
                {
                    "referenceId": reference,
                    "title": "Stock",
                    "quantity": 2,
                    "unit": {"name": "cup"},
                    "food": {"name": "water"},
                    "originalText": "2 cups water",
                    "note": "cold",
                    "substitutions": [{"note": "or broth"}],
                }
            ],
            "recipeInstructions": [
                {
                    "text": "Boil.",
                    "summary": "Heat",
                    "ingredientReferences": [{"referenceId": reference}],
                }
            ],
            "orgURL": URL,
            "settings": {"showAssets": False},
            "extras": {"key": "value"},
            "notes": [{"title": "Note", "text": "Serve hot."}],
            "nutrition": {"proteinContent": "4"},
            "recipeServings": 2,
            "tags": [{"name": "Fast"}],
            "recipeCategory": [{"name": "Lunch"}],
        }
        self.request.side_effect = ["soup", {"recipeIngredient": []}]
        result = await self.tool(
            text={**export, "image": "abc", "assets": [{}], "comments": ["x"]},
            include_tags=False,
        )
        self.assertNotIn("source_image_url", result)
        self.assertEqual(result["importer"], "html")
        self.assertEqual(self.draft(), {**export, "tags": []})
        self.assertEqual(self.request.call_count, 2)

    async def test_snake_case_archive_json_honors_flags_and_source(self):
        export = {
            "name": "Soup",
            "slug": "soup",
            "group_id": str(uuid4()),
            "recipe_ingredient": [{"note": "salt", "reference_id": str(uuid4())}],
            "recipe_instructions": [{"text": "Salt."}],
            "recipe_category": [{"name": "Lunch"}],
            "tags": [{"name": "Fast"}],
            "org_url": URL,
            "image": "key",
            "comments": [],
            "assets": [],
        }
        self.request.side_effect = ["soup", {"recipeIngredient": []}]
        await self.tool(
            text=json.dumps(export), url=URL + "-other", include_categories=False
        )
        draft = self.draft()
        self.assertFalse(set(draft) & {"image", "comments", "assets", "org_url"})
        self.assertEqual(draft["orgURL"], URL + "-other")
        self.assertEqual(draft["tags"], export["tags"])
        self.assertFalse(draft.get("recipe_category"))
        self.assertFalse(draft.get("recipeCategory"))
        self.assertEqual(draft["recipe_ingredient"], export["recipe_ingredient"])

    async def test_native_only_from_supplied_json_not_html_or_scrape(self):
        export = {
            "name": "Soup",
            "slug": "soup",
            "groupId": str(uuid4()),
            "recipeIngredient": [{"note": "salt", "referenceId": str(uuid4())}],
        }
        html = f'<script type="application/ld+json">{json.dumps(export)}</script>'
        with self.assertRaises(ToolError):
            await self.tool(text=html)
        self.request.assert_not_called()
        self.request.return_value = export
        with self.assertRaises(ToolError):
            await self.tool(url=URL)
        self.request.assert_called_once_with(
            "POST", SCRAPE, json={"url": URL, "useOpenAI": False}
        )

    async def test_reject_malformed_native_rows_before_write(self):
        export = {
            "name": "Soup",
            "slug": "soup",
            "groupId": str(uuid4()),
            "recipeIngredient": [{"note": "salt", "referenceId": str(uuid4())}],
        }
        for changes in (
            {"recipeIngredient": ["1 onion"]},
            {"recipeIngredient": [*export["recipeIngredient"], {}]},
            {"recipeIngredient": [{"food": {}, "referenceId": str(uuid4())}]},
            {"recipeInstructions": [{"name": "Step"}]},
            {"recipeIngredient": [{"referencedRecipe": "wrong"}]},
            {"recipeIngredient": [{"note": "salt", "quantity": {}}]},
            {"recipeIngredient": [{"note": "salt", "substitutions": ["sugar"]}]},
            {"recipeCategory": {"name": "Lunch"}},
            {"tags": [{}]},
            {"slug": "../wrong"},
            {"recipe_ingredient": [{"note": "ambiguous"}]},
            {"@type": "Article"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ToolError):
                await self.tool(text={**export, **changes})
        self.assertEqual(self.request.call_count, 0)

    async def test_batch_limits_checked_before_scraping(self):
        for urls in ([], [URL] * 11):
            with self.assertRaises(ToolError):
                await self.tool("import_recipes", urls=urls)
        self.request.assert_not_called()

    async def test_single_zip_write_without_usable_receipt_is_uncertain(self):
        for response in (" ", {"slug": "../path"}, MealieError(0)):
            self.request.reset_mock()
            self.request.side_effect = [response, {"recipeIngredient": []}]
            result = await self.tool(text=RECIPE)
            self.assertEqual(result.get("status"), "verify_recipe")
            self.assertIsNone(result["saved"])
            self.assertIn("do not", result["message"].lower())
            self.assertEqual(self.request.call_count, 1)
            self.draft()
