"""Ambiguous schema.org documents must fail before the ZIP upload."""

import json
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mealie import ImportRejected, MealieClient
from mealie.structured_import import recipe_archive
from tools.recipes import _import_one, register_recipe_tools

RECIPE = {"@type": "Recipe", "name": "Soup", "recipeIngredient": ["water", "salt"]}
ITEM_LIST = {
    "@type": "ItemList",
    "itemListElement": [{"@type": "ListItem", "item": {**RECIPE, "name": "Broth"}}],
}


def script(document):
    return f'<script type="application/ld+json">{json.dumps(document)}</script>'


def draft(document, *, scraped=False):
    payload, _ = recipe_archive(
        document, url=None, scraped=scraped, include_tags=True, include_categories=True
    )
    with ZipFile(BytesIO(payload)) as archive:
        return json.loads(archive.read("recipe.json"))


class ImportRecipeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Mock(spec=MealieClient)
        self.server = FastMCP("test")
        register_recipe_tools(self.server, self.client)

    async def test_native_looking_wrappers_rejected_before_any_request(self):
        menu = {"name": "Menu", "recipeInstructions": [{"text": "Serve both dishes."}]}
        linked = {"@type": "Recipe", "id": "bread", "name": "Bread"}
        for document in (
            {**menu, "results": [RECIPE, ITEM_LIST]},
            json.dumps({**menu, "results": [None, ["label", [ITEM_LIST]]]}),
            {**menu, "related": {"@type": ["Thing", "https://schema.org/ReCiPe"]}},
            {**menu, "results": {"referencedRecipe": linked}},
            {**menu, "results": {"extras": RECIPE}},
            {**menu, "recipeIngredient": [{"note": "salt", "related": RECIPE}]},
            {"name": "Menu", "recipe_ingredient": [{"note": "salt", "item": RECIPE}]},
            {
                "name": "Menu",
                "recipe_instructions": [
                    {"text": "Serve.", "item": {"@type": "http://schema.org/Recipe"}}
                ],
            },
        ):
            with self.subTest(document=document):
                with self.assertRaisesRegex(ToolError, "Multiple recipes"):
                    await self.server.call_tool("import_recipe", {"text": document})
                self.assertEqual(self.client.mock_calls, [])

    async def test_ambiguous_protein_groups_rejected_before_any_request(self):
        for value in (
            "1,200 mg",
            "１,２００ mg",
            "١,٢٠٠ mg",
            "01,200 mg",
            "０００١,2０٠ mg",
            "٠١٢,٣٤٥,٦٧٨ mg",
        ):
            with self.subTest(value=value):
                doc = {**RECIPE, "nutrition": {"proteinContent": value}}
                with self.assertRaisesRegex(ToolError, "nutrition.*grouping"):
                    await self.server.call_tool("import_recipe", {"text": doc})
                self.assertEqual(self.client.mock_calls, [])


class DocumentAmbiguityTests(unittest.TestCase):
    def test_native_links_and_opaque_metadata_are_not_recipe_candidates(self):
        for field, link in (
            ("recipeIngredient", "referencedRecipe"),
            ("recipe_ingredient", "referenced_recipe"),
        ):
            with self.subTest(field=field):
                export = {
                    "name": "Menu",
                    field: [
                        {link: {"@type": "Recipe", "id": "bread", "name": "Bread"}},
                        {"food": {"name": "salt", "extras": {"copy": RECIPE}}},
                    ],
                    "extras": {"@type": 7, "source": ITEM_LIST},
                    "settings": {"@type": None, "@graph": 1},
                }
                self.assertEqual(draft(export), export)

    def test_scraped_wrapper_uses_only_the_schema_recipe(self):
        wrapper = {
            "name": "Menu",
            "recipeInstructions": [{"text": "Serve."}],
            "settings": {"public": True},
            "results": [RECIPE],
        }
        self.assertEqual(draft(wrapper, scraped=True), draft(RECIPE))

    def test_direct_and_nested_recipes_never_upload(self):
        for document in (
            script(RECIPE) + script(ITEM_LIST),
            json.dumps({"@graph": [RECIPE, ITEM_LIST]}),
            [RECIPE, {"results": [[ITEM_LIST]]}],
            {**RECIPE, "related": {"links": ["text", ITEM_LIST]}},
        ):
            with self.subTest(document=document):
                client = Mock(spec=MealieClient)
                with self.assertRaisesRegex(ImportRejected, "Multiple recipes"):
                    _import_one(client, "html", None, document)
                client.request.assert_not_called()

    def test_ambiguous_scrape_stops_after_preview(self):
        client = Mock(spec=MealieClient)
        client.request.return_value = {"mainEntity": RECIPE, "related": ITEM_LIST}
        url = "https://example.org/soup"
        with self.assertRaisesRegex(ImportRejected, "Multiple recipes"):
            _import_one(client, "url", url)
        client.request.assert_called_once_with(
            "POST",
            "/api/recipes/test-scrape-url",
            json={"url": url, "useOpenAI": False},
        )

    def test_one_nested_recipe_ignores_ordinary_scalar_values(self):
        for document in (ITEM_LIST, {"results": [None, ["label", 1, ITEM_LIST]]}):
            with self.subTest(document=document):
                result = draft(document)
                self.assertEqual(result["name"], "Broth")
                self.assertEqual(
                    [row["note"] for row in result["recipeIngredient"]],
                    ["water", "salt"],
                )

    def test_malformed_documents_and_non_schema_context_are_not_skipped(self):
        for document in (
            [RECIPE, False],
            script(RECIPE) + script("invalid"),
            {"@graph": [RECIPE, 1]},
            {**RECIPE, "@graph": None},
            {"mainEntity": [RECIPE, None]},
            {"@context": "https://example.org", "results": [ITEM_LIST]},
            {"@context": {"term": RECIPE}},
        ):
            with self.subTest(document=document), self.assertRaises(ImportRejected):
                draft(document)

    def test_grouped_nutrition_is_rejected_before_upload(self):
        for key, value in (
            ("sodiumContent", "1,200 mg"),
            ("calories", "1,000 kcal"),
            ("proteinContent", " 12,345MG "),
            ("cholesterolContent", "100,000"),
            ("fatContent", "1,234,567 mg"),
            ("sodiumContent", "1,200.50 mg"),
        ):
            with self.subTest(value=value):
                client = Mock(spec=MealieClient)
                document = {**RECIPE, "nutrition": {key: value}}
                with self.assertRaisesRegex(
                    ImportRejected, "nutrition.*grouping"
                ) as err:
                    _import_one(client, "html", None, document)
                self.assertNotIn(value.strip(), str(err.exception))
                client.request.assert_not_called()

    def test_only_decimal_digits_in_numeric_nutrition_are_normalized(self):
        for value, expected in (
            ("1200 mg", "1.2"),
            ("١٢٠٠ mg", "1.2"),
            ("０,１２５ g", "0.125"),
            ("١,٢٥ g", "1.25"),
            ("１,２３４５ g", "1.2345"),
            ("¹,²⁰⁰ mg", "¹,²⁰⁰ mg"),
            ("trace １２ mg", "trace １２ mg"),
        ):
            with self.subTest(value=value):
                doc = {**RECIPE, "nutrition": {"proteinContent": value}}
                self.assertEqual(draft(doc)["nutrition"]["proteinContent"], expected)

    def test_unambiguous_nutrition_keeps_units_and_decimal_magnitude(self):
        nutrition = {
            "calories": "1000 kcal",
            "sodiumContent": "0,125 g",
            "cholesterolContent": "1.25 g",
            "proteinContent": "1,5 g",
            "fatContent": "1250 mg",
            "sugarContent": "2,75 g",
            "fiberContent": "trace",
        }
        self.assertEqual(
            draft({**RECIPE, "nutrition": nutrition})["nutrition"],
            {
                "calories": "1000",
                "sodiumContent": "125",
                "cholesterolContent": "1250",
                "proteinContent": "1.5",
                "fatContent": "1.25",
                "sugarContent": "2.75",
                "fiberContent": "trace",
            },
        )
