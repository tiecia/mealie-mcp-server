"""Native recipe imports through FastMCP, with an in-memory archive and client."""

import json
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, call, patch
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mealie import MealieClient, MealieError
from tools.recipes import register_recipe_tools


def archive(**files):
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as zipped:
        for name, data in files.items():
            zipped.writestr(name, data)
    return buffer.getvalue()


class NativeSubstitutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Mock(spec=MealieClient)
        self.server = FastMCP("test")
        register_recipe_tools(self.server, self.client)
        self.food = {"id": str(uuid4()), "name": "water"}
        self.alt = {"id": str(uuid4()), "name": "stock"}
        self.client.page.return_value = {"items": [self.alt], "total": 1}
        self.reference = uuid4()
        self.row = {"food": self.food, "referenceId": str(self.reference)}
        self.choice = {"substituteFoodId": self.alt["id"], "note": "unsalted"}
        self.client.request.return_value = {"slug": "soup", "recipeIngredient": []}

    async def tool(self, name, **params):
        result = await self.server.call_tool(name, params)
        return result[1] if isinstance(result, tuple) else json.loads(result[0].text)

    async def upload(self, content):
        with patch(
            "tools.recipes.read_upload", return_value=("soup.zip", content)
        ) as read:
            result = await self.tool("import_recipe_archive", archive_path="soup.zip")
        read.assert_called_once_with("soup.zip")
        return result

    async def native(self, doc, zipped):
        if zipped:
            return await self.upload(archive(**{"soup.json": json.dumps(doc)}))
        return await self.tool("import_recipe", text=json.dumps(doc))

    async def test_unknown_link_with_note_rejected_before_either_write(self):
        for zipped, field, key in (
            (False, "recipeIngredient", "substituteFoodId"),
            (True, "recipe_ingredient", "substitute_food_id"),
        ):
            with self.subTest(zipped=zipped):
                self.client.reset_mock()
                stale = {key: str(uuid4()), "note": "stock"}
                doc = {"name": "Soup", field: [{**self.row, "substitutions": [stale]}]}
                with self.assertRaisesRegex(ToolError, "[Ss]ubstitut"):
                    await self.native(doc, zipped)
                self.client.page.assert_called_once_with(
                    "/api/foods", page=1, per_page=250
                )
                self.client.request.assert_not_called()

    async def test_valid_links_checked_across_pages_preserve_exact_payload(self):
        uid = self.alt["id"]
        choices = [
            {
                "substitute_food_id": uid,
                "substitute_food": self.alt,
                "note": " unsalted ",
            },
            {"note": "omit"},
            {"substitute_food_id": None, "substitute_food": None, "note": "omit"},
        ]
        reference = "abcdef01-2345-5678-9abc-def012345678"
        second = {"food": self.food, "substitutions": [self.choice]}
        saved = [
            {
                "food": self.food,
                "referenceId": reference,
                "substitutions": [self.choice, {"note": "omit"}, {"note": "omit"}],
            },
            second,
        ]
        for zipped, field in ((False, "recipe_ingredient"), (True, "recipeIngredient")):
            with self.subTest(zipped=zipped):
                self.client.reset_mock()
                self.client.page.side_effect = [
                    {"items": [self.food], "total": 2},
                    {"items": [self.alt], "total": 2},
                ]
                self.client.request.side_effect = ["soup", {"recipeIngredient": saved}]
                first = {"food": self.food, "substitutions": choices}
                if zipped:
                    first["reference_id"] = reference.replace("-", "")
                else:
                    first["referenceId"] = reference.upper()
                doc = {"name": "Soup", field: [first, second]}
                payload = archive(
                    **{"soup.json": json.dumps(doc), "image.webp": b"image"}
                )
                result = (
                    await self.upload(payload)
                    if zipped
                    else await self.native(doc, False)
                )
                self.assertEqual(
                    self.client.page.call_args_list,
                    [
                        call("/api/foods", page=1, per_page=250),
                        call("/api/foods", page=2, per_page=250),
                    ],
                )
                post, get = self.client.request.call_args_list
                self.assertEqual(post.args, ("POST", "/api/recipes/create/zip"))
                self.assertEqual(get.args, ("GET", "/api/recipes/soup"))
                content = post.kwargs["files"]["archive"][1]
                if zipped:
                    self.assertEqual(content, payload)
                else:
                    with ZipFile(BytesIO(content)) as sent:
                        self.assertEqual(json.loads(sent.read("recipe.json")), doc)
                self.assertEqual(
                    result["ingredient_review"], {"status": "ready", "unresolved": []}
                )
                self.assertTrue(result["saved"])
                self.assertFalse(result["usedAi"])

    async def test_catalog_unavailable_or_invalid_does_not_post_or_echo(self):
        doc = {
            "name": "Soup",
            "recipeIngredient": [{**self.row, "substitutions": [self.choice]}],
        }
        for failure in (
            MealieError(503),
            ValueError("private detail"),
            {"items": [], "total": 1},
        ):
            with self.subTest(failure=type(failure)):
                self.client.page.side_effect = [failure]
                with self.assertRaises(ToolError) as error:
                    await self.native(doc, False)
                self.assertNotIn("private detail", str(error.exception))
                self.client.request.assert_not_called()

    async def test_invalid_alternatives_are_not_downgraded_to_notes(self):
        uid = self.alt["id"]
        invalid = [
            [self.choice, {"substitute_food_id": uid.upper()}],
            [{**self.choice, "substitute_food_id": str(uuid4())}],
            [{**self.choice, "substitute_food_id": None}],
            [{**self.choice, "substituteFood": self.food}],
            [{"substitute_food": self.alt, "note": "omit"}],
            [{"food_id": uid, "note": "omit"}],
            [{"substituteFoodID": uid, "note": "omit"}],
            [{"substituteFoodId": "", "note": "omit"}],
            [{"substitute_food_id": False, "note": "omit"}],
            [{"substituteFoodId": "malformed", "note": "omit"}],
            [{**self.choice, "note": 2}],
            [{"note": " "}],
            None,
            [None],
            "omit",
        ]
        for zipped in (False, True):
            for i, choices in enumerate(invalid):
                with self.subTest(zipped=zipped, case=i):
                    row = {**self.row, "substitutions": choices}
                    with self.assertRaises(ToolError):
                        await self.native(
                            {"name": "Soup", "recipeIngredient": [row]}, zipped
                        )
                    self.client.request.assert_not_called()
        self.client.page.assert_not_called()

    async def test_malformed_and_ambiguous_zip_rejected_without_write(self):
        valid = '{"name":"Soup","recipe_ingredient":[]}'
        cases = [
            b"not a zip",
            archive(**{"image.webp": b"image"}),
            archive(**{"a.json": valid, "b.json": valid}),
            archive(**{"soup.JSON": valid}),
            archive(**{"soup.json": "[{}]"}),
            archive(**{"soup.json": "private detail"}),
            archive(
                **{
                    "soup.json": '{"name":"Soup","recipeIngredient":[],"recipeIngredient":[]}'
                }
            ),
            archive(
                **{
                    "soup.json": '{"name":"Soup","recipe_ingredient":[],"recipeIngredient":[]}'
                }
            ),
            archive(**{"soup.json": '{"name":"Soup","recipeIngredient":[null]}'}),
        ]
        for i, content in enumerate(cases):
            with self.subTest(case=i):
                with self.assertRaises(ToolError) as error:
                    await self.upload(content)
                self.assertNotIn("private detail", str(error.exception))
                self.client.request.assert_not_called()
        self.client.page.assert_not_called()

    async def test_zip_json_size_checked_before_decompression(self):
        content = archive(**{"soup.json": '{"name":"Soup"}' + " " * 4_000_001})
        with patch.object(ZipFile, "open") as opening:
            with self.assertRaises(ToolError):
                await self.upload(content)
            opening.assert_not_called()
        self.client.request.assert_not_called()

    async def test_reference_readback_matches_uuid_value_or_exact_legacy_text(self):
        ref = str(self.reference)
        row = {"food": self.food, "substitutions": [self.choice]}
        for source, readback, status in (
            (ref, {"reference_id": self.reference.hex.upper()}, "ready"),
            ("line-A", {"referenceId": "line-A"}, "ready"),
            ("line-A", {"referenceId": "line-a"}, "needs_resolution"),
            (ref, {}, "needs_resolution"),
            (ref, {"referenceId": None}, "needs_resolution"),
            (ref, {"referenceId": [ref]}, "needs_resolution"),
            ([ref], {"referenceId": [ref]}, "needs_resolution"),
            (ref, {"referenceId": ref.replace("-", "--", 1)}, "needs_resolution"),
            (f"{{{ref}}}", {"referenceId": ref}, "needs_resolution"),
            (ref, {"referenceId": ref, "reference_id": ref}, "needs_resolution"),
        ):
            with self.subTest(source=source, readback=readback):
                doc = {
                    "name": "Soup",
                    "recipeIngredient": [{**row, "referenceId": source}],
                }
                self.client.request.side_effect = [
                    "soup",
                    {"recipeIngredient": [{**row, **readback}]},
                ]
                result = await self.native(doc, zipped=False)
                self.assertTrue(result["saved"])
                review = result["ingredient_review"]
                self.assertEqual(review["status"], status)
                if status == "needs_resolution":
                    self.assertEqual(
                        review["unresolved"][0]["missing"], ["substitutions"]
                    )

    async def test_lost_or_changed_alternatives_report_saved_index_without_retry(self):
        choices = [self.choice, {"note": "omit"}]
        row = {**self.row, "substitutions": choices}
        first = {"food": self.food}
        source = {**row, "referenceId": self.reference.hex}
        doc = {"name": "Soup", "recipeIngredient": [first, source]}
        for i, changed in enumerate(
            (
                [],
                [self.row],
                [{**row, "substitutions": [self.choice]}],
                [{**row, "substitutions": choices[::-1]}],
                [{**row, "referenceId": str(uuid4())}],
                [
                    {
                        **row,
                        "substitutions": [
                            {"substituteFoodId": self.alt["id"]},
                            choices[1],
                        ],
                    }
                ],
                [
                    {
                        **row,
                        "substitutions": [
                            {**self.choice, "substituteFoodId": str(uuid4())},
                            choices[1],
                        ],
                    }
                ],
                [{**row, "substitutions": [self.choice, {"note": "changed"}]}],
                [{**row, "substitutions": [None]}],
                [None],
            )
        ):
            with self.subTest(case=i):
                self.client.reset_mock()
                self.client.request.side_effect = [
                    "soup",
                    {"recipeIngredient": [first, *changed]},
                ]
                result = await self.native(doc, zipped=bool(i % 2))
                self.assertIs(result["saved"], True)
                self.assertEqual(result["slug"], "soup")
                review = result["ingredient_review"]
                self.assertEqual(review["status"], "needs_resolution")
                (issue,) = review["unresolved"]
                self.assertEqual(issue["index"], 1)
                self.assertEqual(issue["missing"], ["substitutions"])
                self.assertEqual(
                    [c.args[0] for c in self.client.request.call_args_list],
                    ["POST", "GET"],
                )

    async def test_note_only_loss_merges_with_food_issue_without_catalog(self):
        row = {"note": "water", "substitutions": [{"note": "omit"}, {"note": "omit"}]}
        doc = {"name": "Soup", "recipe_ingredient": [row]}
        saved = {**row, "substitutions": [{"note": "omit"}]}
        self.client.request.side_effect = ["soup", {"recipeIngredient": [saved]}]
        result = await self.native(doc, True)
        self.assertEqual(
            result["ingredient_review"],
            {
                "status": "needs_resolution",
                "unresolved": [
                    {"index": 0, "input": "water", "missing": ["food", "substitutions"]}
                ],
            },
        )
        self.client.page.assert_not_called()

    async def test_matching_snake_case_read_and_unavailable_review(self):
        row = {**self.row, "substitutions": [{"note": "omit"}]}
        doc = {"name": "Soup", "recipeIngredient": [row]}
        read_row = {
            "food": self.food,
            "reference_id": row["referenceId"],
            "substitutions": row["substitutions"],
        }
        self.client.request.side_effect = [
            "soup",
            {"recipe_ingredient": [read_row]},
            "soup",
            MealieError(503),
        ]
        for zipped, status in ((False, "ready"), (True, "unavailable")):
            result = await self.native(doc, zipped)
            self.assertTrue(result["saved"])
            self.assertEqual(result["slug"], "soup")
            self.assertEqual(result["ingredient_review"]["status"], status)
        self.client.page.assert_not_called()
        self.assertEqual(self.client.request.call_count, 4)

    async def test_web_recipe_ignores_substitution_metadata_without_lookup(self):
        doc = {
            "@type": "Recipe",
            "name": "Soup",
            "recipeIngredient": [
                {
                    "@type": "PropertyValue",
                    "name": "water",
                    "substitutions": [self.choice],
                }
            ],
        }
        self.client.request.side_effect = ["soup", {"recipeIngredient": [self.row]}]
        result = await self.tool("import_recipe", text=doc)
        self.assertEqual(result["ingredient_review"]["status"], "ready")
        self.client.page.assert_not_called()

    async def test_batch_does_not_echo_rejected_userinfo(self):
        marker = uuid4().hex
        rejected = f"https://{marker}@example.invalid/soup"
        good = "https://example.invalid/next"
        self.client.request.side_effect = [MealieError(503)]
        result = await self.tool("import_recipes", urls=[rejected, good])
        first, second = result["items"]
        self.assertEqual(first["status"], "failed")
        self.assertIs(first["saved"], False)
        self.assertFalse(marker in json.dumps(result))
        self.assertIsNone(first["url"])
        self.assertEqual(second["url"], good)
        self.client.request.assert_called_once_with(
            "POST",
            "/api/recipes/test-scrape-url",
            json={"url": good, "useOpenAI": False},
        )
