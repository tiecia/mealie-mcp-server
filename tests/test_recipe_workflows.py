"""Run through FastMCP, including argument and result validation."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mealie import MealieClient, MealieError
from tools import register_all_tools


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Mock(spec=MealieClient)
        self.server = FastMCP("mealie")
        register_all_tools(self.server, self.client)

    async def tool(self, tool, **params):
        result = await self.server.call_tool(tool, params)
        if isinstance(result, tuple):
            return result[1]
        return json.loads(result[0].text)

    async def test_cookbooks_list_is_serializable(self):
        books = [{"name": "Soup", "id": str(uuid4())}]
        self.client.request.return_value = books
        self.assertEqual(
            (await self.tool("update_cookbooks", cookbooks=books))["items"], books
        )
        self.client.request.assert_called_once_with(
            "PUT", "/api/households/cookbooks", json=books
        )

    async def test_bulk_uses_slugs_and_validates_before_writes(self):
        key = str(uuid4())
        current = {
            "public": True,
            "showAssets": True,
            "disableComments": False,
            "showNutrition": True,
            "landscapeView": False,
            "locked": False,
        }
        before = {"slug": "soup", "id": key, "settings": current}
        self.client.request.side_effect = [
            before,
            {"success": True},
            {**before, "settings": {**current, "public": False}},
        ]
        await self.tool(
            "organize_recipes", recipe_ids=[key, "soup"], settings={"public": False}
        )
        posts = [
            c.kwargs["json"]
            for c in self.client.request.call_args_list
            if c.args[0] == "POST"
        ]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["recipes"], ["soup"])
        self.assertEqual(posts[0]["settings"], {**current, "public": False})

    async def test_bulk_reports_backend_silent_failure(self):
        key = str(uuid4())
        original = {"id": key, "slug": "soup", "tags": []}
        self.client.request.side_effect = [
            original,
            {"name": "Lunch", "id": str(uuid4())},
            {"success": True},
            original,
        ]
        v = await self.tool("organize_recipes", recipe_ids=[key], tags=["lunch"])
        self.assertEqual(v["status"], "verify_recipes")
        self.assertEqual(v["unverified"], ["soup"])

    async def test_bulk_rejects_invalid_settings(self):
        with self.assertRaises(ToolError):
            await self.tool(
                "organize_recipes", recipe_ids=["soup"], settings={"ignore": True}
            )
        self.client.request.assert_not_called()

    async def test_bulk_missing_second_organizer_does_not_write_first(self):
        self.client.request.side_effect = [
            {"id": str(uuid4()), "slug": "soup"},
            {"name": "Soup", "id": str(uuid4())},
            MealieError(404),
        ]
        with self.assertRaises(ToolError):
            await self.tool(
                "organize_recipes",
                recipe_ids=["soup"],
                categories=["soup"],
                tags=["unknown"],
            )
        self.assertTrue(
            all(c.args[0] == "GET" for c in self.client.request.call_args_list)
        )

    async def test_raw_json_and_saved_review(self):
        from io import BytesIO
        from zipfile import ZipFile

        doc = {"@type": "Recipe", "name": "Soup", "recipeIngredient": ["1 onion"]}
        self.client.request.side_effect = [
            "soup",
            {"recipeIngredient": [{"note": "1 onion"}]},
        ]
        v = await self.tool("import_recipe", text=json.dumps(doc))
        post, read = self.client.request.call_args_list
        self.assertEqual(post.args, ("POST", "/api/recipes/create/zip"))
        with ZipFile(BytesIO(post.kwargs["files"]["archive"][1])) as archive:
            draft = json.loads(archive.read("recipe.json"))
        self.assertEqual(
            draft["recipeIngredient"], [{"note": "1 onion", "originalText": "1 onion"}]
        )
        self.assertEqual(read.args, ("GET", "/api/recipes/soup"))
        self.assertEqual(v["slug"], "soup")
        self.assertFalse(v["usedAi"])
        self.assertEqual(v["ingredient_review"]["status"], "needs_resolution")

    async def test_archive_rejects_a_menu_with_competing_recipes_before_upload(self):
        from zipfile import ZipFile

        menu = {
            "name": "Dinner Menu",
            "recipe_instructions": [{"text": "Serve both dishes."}],
            "results": [
                {"@type": "Recipe", "name": "Soup"},
                {"item": {"@type": ["https://schema.org/Recipe"], "name": "Bread"}},
            ],
        }
        self.client.request.side_effect = ["dinner-menu", {"recipeIngredient": []}]
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "menu.zip"
            with ZipFile(archive, "w") as zipped:
                zipped.writestr("menu.json", json.dumps(menu))
            with self.assertRaisesRegex(ToolError, "Multiple recipes"):
                await self.tool("import_recipe_archive", archive_path=str(archive))
        self.client.request.assert_not_called()
        self.client.page.assert_not_called()

    async def test_archive_does_not_report_failure_after_commit(self):
        from zipfile import ZipFile

        self.client.request.side_effect = ["soup", MealieError(503)]
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "recipe.zip"
            with ZipFile(archive, "w") as zipped:
                zipped.writestr("soup.json", '{"name":"Soup","recipeIngredient":[]}')
            result = await self.tool("import_recipe_archive", archive_path=str(archive))
        self.assertEqual(result["slug"], "soup")
        self.assertEqual(result["ingredient_review"]["status"], "unavailable")
        self.assertEqual(
            [c.args[0] for c in self.client.request.call_args_list], ["POST", "GET"]
        )

    async def test_preview_no_save_or_ai(self):
        self.client.request.return_value = {"name": "Soup"}
        url = "https://example.com/soup"
        self.assertEqual(
            (await self.tool("preview_recipe", url=url))["recipe"]["name"], "Soup"
        )
        self.client.request.assert_called_once_with(
            "POST",
            "/api/recipes/test-scrape-url",
            json={"url": url, "useOpenAI": False},
        )

    async def test_no_implicit_ai(self):
        with self.assertRaises(ToolError):
            await self.tool("parse_ingredients", ingredients=["egg"], parser="openai")
        with self.assertRaises(ToolError):
            await self.tool("import_recipe", text="Slice the onions.")
        self.client.request.assert_not_called()

    async def test_substitutions_survive_review_and_resubmission(self):
        self.catalog()
        alt = {"substituteFoodId": self.food["id"], "note": "if needed"}
        self.client.request.return_value = [
            {
                "ingredient": {
                    "food": {"name": "Pea"},
                    "substitutions": [alt, {"note": "omit"}],
                },
                "confidence": {"average": 0.9},
            }
        ]
        review = await self.tool("parse_ingredients", ingredients=["peas or chickpeas"])
        row = review["items"][0]["ingredient"]
        self.assertEqual(
            row["substitutions"],
            [{"food_id": self.food["id"], "note": "if needed"}, {"note": "omit"}],
        )
        row.pop("food")
        row["note"] = "peas"
        self.client.request.return_value = {"slug": "soup"}
        await self.tool("update_recipe", slug="soup", ingredients=[row])
        self.assertEqual(
            self.client.request.call_args.kwargs["json"]["recipeIngredient"][0][
                "substitutions"
            ],
            [alt, {"note": "omit"}],
        )

    async def test_stale_substitution_blocks_creation(self):
        self.catalog()
        row = {"food_id": self.food["id"], "substitutions": [{"food_id": str(uuid4())}]}
        result = await self.tool("create_recipe", name="Soup", ingredients=[row])
        self.assertIn("invalid_substitute_food_id", result["items"][0]["issues"])
        self.client.request.assert_not_called()

    async def test_no_unintended_note_fallback(self):
        self.catalog()
        result = await self.tool(
            "create_recipe",
            name="Soup",
            ingredients=[{"unit_id": self.unit["id"], "note": "drained"}],
        )
        self.assertEqual(result["status"], "needs_resolution")
        self.client.request.assert_not_called()

    async def test_mixed_rows_and_confidence_boundary(self):
        self.catalog()
        self.client.request.side_effect = [
            [
                {
                    "ingredient": {"food": {"name": "Chickpeas"}, "quantity": 2},
                    "confidence": {"average": 0.85},
                }
            ],
            "soup",
            {"slug": "soup"},
        ]
        result = await self.tool(
            "create_recipe",
            name="Soup",
            ingredients=[{"note": "for the sauce"}, "2 chickpeas"],
        )
        self.assertEqual(result["slug"], "soup")
        rows = self.client.request.call_args.kwargs["json"]["recipeIngredient"]
        self.assertEqual(rows[0], {"note": "for the sauce"})
        self.assertNotIn("unit", rows[1])
        self.assertEqual(rows[1]["food"]["id"], self.food["id"])
        self.assertEqual(rows[1]["originalText"], "2 chickpeas")

    async def test_alias_on_later_page_and_conflicting_match(self):
        self.catalog()
        other = {"name": "Bean", "id": str(uuid4())}
        self.client.page.side_effect = [
            {"items": [other], "total": 2},
            {"items": [self.food], "total": 2},
        ]
        result = await self.tool("list_foods", search="Garbanzo", per_page=1)
        self.assertEqual([self.food], result["items"])
        self.assertEqual(result["total"], 1)
        other["aliases"] = self.food["aliases"]
        self.client.page.side_effect = [{"items": [other, self.food], "total": 2}] * 2
        result = await self.tool(
            "create_recipe", name="Soup", ingredients=[{"food": "Garbanzo beans"}]
        )
        self.assertEqual(result["items"][0]["issues"], ["ambiguous_food"])
        self.assertEqual(len(result["items"][0]["candidates"]["food"]), 2)
        with self.assertRaises(ToolError):
            await self.tool("create_food", name="Garbanzo beans")
        self.client.request.assert_not_called()

    async def test_incomplete_catalog_prevents_creation(self):
        self.catalog()
        self.client.page.side_effect = [
            {"items": [self.food], "total": 2},
            {"items": [], "total": 2},
        ]
        with self.assertRaises(ToolError):
            await self.tool("create_food", name="Pear")
        self.client.request.assert_not_called()

    async def test_partial_create_reconciles_without_retry_or_delete(self):
        self.client.request.side_effect = [
            "soup",
            MealieError(0),
            {"slug": "soup", "description": "done"},
        ]
        result = await self.tool("create_recipe", name="Soup", description="done")
        self.assertEqual(result["status"], "verify_recipe")
        self.assertEqual(result["recipe"]["description"], "done")
        self.assertEqual(
            [c.args[0] for c in self.client.request.call_args_list],
            ["POST", "PATCH", "GET"],
        )

    async def test_preview_scrape_failure_is_not_a_recipe(self):
        self.client.request.return_value = (
            "recipe_scrapers was unable to scrape this URL"
        )
        with self.assertRaises(ToolError):
            await self.tool("preview_recipe", url="https://example.com/")
        self.client.request.assert_called_once()

    async def test_conflicting_id_and_alias(self):
        self.catalog()
        result = await self.tool(
            "update_recipe",
            slug="soup",
            ingredients=[{"food": "lentils", "food_id": self.food["id"]}],
        )
        self.assertEqual(result["items"][0]["issues"], ["invalid_food_id"])
        self.client.request.assert_not_called()

    async def test_duplicate_alias_cannot_replace_other_record(self):
        self.catalog()
        current = {"id": str(uuid4()), "name": "Pear"}
        self.client.request.return_value = current
        with self.assertRaises(ToolError):
            await self.tool(
                "update_food", item_id=current["id"], add_aliases=["Chickpeas"]
            )
        self.client.request.assert_called_once_with(
            "GET", "/api/foods/" + current["id"]
        )

    async def test_structured_json_document(self):
        doc = {"@type": "Recipe", "name": "Soup", "recipeInstructions": "Boil."}
        self.client.request.side_effect = [
            "soup",
            {"recipeIngredient": [{"food": {"id": str(uuid4())}}]},
        ]
        result = await self.tool("import_recipe", text=doc)
        post, read = self.client.request.call_args_list
        self.assertEqual(post.args, ("POST", "/api/recipes/create/zip"))
        self.assertEqual(post.kwargs["files"]["archive"][2], "application/zip")
        self.assertEqual(read.args, ("GET", "/api/recipes/soup"))
        self.assertTrue(result["saved"])
        self.assertFalse(result["usedAi"])
        self.assertEqual(result["ingredient_review"]["status"], "ready")

    def catalog(self):
        self.food = {
            "id": str(uuid4()),
            "name": "Chickpea",
            "pluralName": "Chickpeas",
            "aliases": [{"name": "Garbanzo beans"}],
        }
        self.unit = {
            "id": str(uuid4()),
            "name": "Cup",
            "abbreviation": "c",
            "aliases": [],
        }
        self.client.page.side_effect = lambda path, **kwargs: {
            "items": [self.food if path == "/api/foods" else self.unit],
            "total": 1,
        }

    async def test_unknown_ingredient_never_writes(self):
        self.catalog()
        self.client.request.return_value = [
            {
                "ingredient": {
                    "food": {"name": "Kumquats"},
                    "unit": {"name": "baskets"},
                    "quantity": 2,
                },
                "confidence": {"average": 0.98},
            }
        ]
        for tool, kwargs in [
            ("create_recipe", {"name": "Soup"}),
            ("update_recipe", {"slug": "soup"}),
        ]:
            result = await self.tool(tool, ingredients=["2 baskets kumquats"], **kwargs)
            self.assertEqual(result["status"], "needs_resolution")
            self.assertFalse(result["saved"])
            self.assertEqual(
                set(result["items"][0]["issues"]), {"unknown_food", "unknown_unit"}
            )
        self.assertEqual(
            [c.args[1] for c in self.client.request.call_args_list],
            ["/api/parser/ingredients"] * 2,
        )

    async def test_alias_unit_and_confidence(self):
        self.catalog()
        self.client.request.return_value = [
            {
                "ingredient": {
                    "food": {"name": "Garbanzo beans"},
                    "unit": {"name": "c"},
                    "quantity": 2,
                    "note": "drained",
                },
                "confidence": {"average": 0.7},
            }
        ]
        result = await self.tool(
            "parse_ingredients", ingredients=["2 c garbanzo beans, drained"]
        )
        item = result["items"][0]
        self.assertIn("low_confidence", item["issues"])
        self.assertEqual(item["ingredient"]["food_id"], self.food["id"])
        self.assertEqual(item["ingredient"]["unit_id"], self.unit["id"])
        self.assertEqual(item["ingredient"]["note"], "drained")

    async def test_structured_replacement_retains_references_and_reuses_ids(self):
        self.catalog()
        ref = str(uuid4())
        self.client.request.return_value = {"slug": "soup"}
        row = {
            "food_id": self.food["id"],
            "unit_id": self.unit["id"],
            "quantity": 2,
            "note": "drained",
        }
        await self.tool(
            "update_recipe",
            slug="soup",
            ingredients=[{**row, "reference_id": ref}, row],
        )
        rows = self.client.request.call_args.kwargs["json"]["recipeIngredient"]
        self.assertEqual(rows[0]["referenceId"], ref)
        self.assertEqual(rows[0]["food"]["name"], "Chickpea")
        self.assertEqual(rows[1]["unit"]["id"], self.unit["id"])
        self.assertEqual(self.client.page.call_count, 2)
        self.client.request.assert_called_once()

    async def test_stale_id_never_writes(self):
        self.catalog()
        v = await self.tool(
            "update_recipe", slug="soup", ingredients=[{"food_id": str(uuid4())}]
        )
        self.assertEqual(v["status"], "needs_resolution")
        self.client.request.assert_not_called()

    async def test_explicit_note_only(self):
        self.client.request.return_value = {"slug": "soup"}
        await self.tool(
            "update_recipe", slug="soup", ingredients=[{"note": "Salt to taste"}]
        )
        self.assertEqual(
            self.client.request.call_args.kwargs["json"]["recipeIngredient"],
            [{"note": "Salt to taste"}],
        )

    async def test_alias_duplicate_and_append(self):
        self.catalog()
        result = await self.tool("create_food", name="  GARBANZO beans ")
        self.assertEqual(result["id"], self.food["id"])
        self.client.request.assert_not_called()
        self.client.request.side_effect = [self.food, {"id": self.food["id"]}]
        await self.tool(
            "update_food", item_id=self.food["id"], add_aliases=["Chana", "chana"]
        )
        self.assertEqual(
            self.client.request.call_args.kwargs["json"]["aliases"],
            [{"name": "Garbanzo beans"}, {"name": "Chana"}],
        )

    async def test_catalog_search_alias(self):
        self.catalog()
        result = await self.tool("list_foods", search="Garbanzo")
        self.assertEqual(result["items"][0]["id"], self.food["id"])
        self.assertFalse(self.client.page.call_args.kwargs.get("search"))

    async def test_invalid_instruction_prevents_creation(self):
        with self.assertRaises(ToolError):
            await self.tool(
                "create_recipe", name="Soup", instructions=[{"title": "Prep"}]
            )
        self.client.request.assert_not_called()
