"""Catalog decisions through FastMCP, with no live Mealie requests."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from mealie import MealieClient
from tools import register_organizer_tools, register_recipe_tools


class CatalogReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.food: dict = {
            "id": str(uuid4()),
            "name": "Chickpea",
            "pluralName": "Chickpeas",
            "aliases": [{"name": "Garbanzo beans"}],
        }
        self.unit: dict = {"id": str(uuid4()), "name": "Cup", "abbreviation": "c"}
        self.other: dict = {"id": str(uuid4()), "name": "Lentils"}
        self.foods = [self.food, self.other]
        self.units = [self.unit]
        self.client = Mock(spec=MealieClient)
        self.client.page.side_effect = self.page
        self.server = FastMCP("mealie")
        register_recipe_tools(self.server, self.client)
        register_organizer_tools(self.server, self.client)

    def page(self, path, **kwargs):
        rows = {"/api/foods": self.foods, "/api/units": self.units}[path]
        return {"items": rows, "total": len(rows)}

    async def raw_review(self, line, *, create=False, **parsed):
        # Mealie may have already replaced the parser's words with catalog objects.
        answer = {
            "ingredient": {"quantity": 2, "food": self.food, **parsed},
            "confidence": {"average": 1},
        }
        self.client.request.reset_mock()
        self.client.request.side_effect = [
            [answer],
            *(["soup"] if create else []),
            {"slug": "soup"},
        ]
        tool = "create_recipe" if create else "update_recipe"
        params = {"name": "Soup"} if create else {"slug": "soup"}
        _, report = await self.server.call_tool(tool, {"ingredients": [line], **params})
        self.client.request.assert_called_once_with(
            "POST",
            "/api/parser/ingredients",
            json={"parser": "nlp", "ingredients": [line]},
        )
        self.assertEqual(report["status"], "needs_resolution")
        self.assertFalse(report["saved"])
        self.assertEqual(report["unresolved"], [0])
        item = report["items"][0]
        self.assertEqual(item["input"], line)
        self.assertEqual(item["ingredient"]["original_text"], line)
        self.assertTrue(item["issues"])
        return item

    async def test_fuzzy_food_substrings_and_extra_words_block_create(self):
        for line in ("2 chickpeaz", "2 black chickpeas", "2 chickpeas, drained"):
            with self.subTest(line=line):
                item = await self.raw_review(line, create=True)
                self.assertNotIn("food_id", item["ingredient"])
                self.assertEqual(item["candidates"]["food"][0]["id"], self.food["id"])

    async def test_fuzzy_unit_blocks_update_even_with_exact_food(self):
        item = await self.raw_review("2 cupp chickpeas", unit=self.unit)
        self.assertNotIn("unit_id", item["ingredient"])
        self.assertEqual(item["candidates"]["unit"][0]["id"], self.unit["id"])

    async def test_name_only_parser_cannot_link_a_substring(self):
        item = await self.raw_review("2 black chickpeas", food={"name": "Chickpeas"})
        self.assertNotIn("food_id", item["ingredient"])

    async def test_parser_note_does_not_prove_ids_for_a_complex_line(self):
        self.other["aliases"] = [{"name": "Chickpeas"}]
        item = await self.raw_review(
            "2 c chickpeas, drained", unit=self.unit, note="drained"
        )
        self.assertEqual(item["ingredient"]["note"], "drained")
        for kind, row in (("food", self.food), ("unit", self.unit)):
            self.assertNotIn(kind + "_id", item["ingredient"])
            self.assertEqual(item["candidates"][kind][0]["id"], row["id"])
        self.assertIn("ambiguous_food", item["issues"])
        self.assertEqual(len(item["candidates"]["food"]), 2)

    async def test_exact_name_only_note_suggestions_still_need_review(self):
        item = await self.raw_review(
            "2 chickpeas, drained", food={"name": "Chickpeas"}, note="drained"
        )
        self.assertEqual(item["ingredient"]["food_id"], self.food["id"])
        self.assertEqual(item["candidates"]["food"][0]["id"], self.food["id"])

    async def test_source_disagrees_with_returned_id(self):
        item = await self.raw_review("2 lentils")
        self.assertNotIn("food_id", item["ingredient"])
        self.assertCountEqual(
            [c["id"] for c in item["candidates"]["food"]],
            [self.food["id"], self.other["id"]],
        )

    async def test_ambiguous_aliases_need_review_but_explicit_ids_disambiguate(self):
        self.other["aliases"] = [{"name": "GARbanzo beans"}]
        self.units.append(
            {"id": str(uuid4()), "name": "Can", "aliases": [{"name": "C"}]}
        )
        line = "2 c garbanzo beans"
        item = await self.raw_review(line, unit=self.unit)
        for kind, rows in (("food", self.foods), ("unit", self.units)):
            self.assertIn("ambiguous_" + kind, item["issues"])
            self.assertNotIn(kind + "_id", item["ingredient"])
            self.assertCountEqual(
                [c["id"] for c in item["candidates"][kind]], [r["id"] for r in rows]
            )
        reviewed = {
            "original_text": line,
            "quantity": 2,
            "food": "garbanzo beans",
            "food_id": self.food["id"],
            "unit": "c",
            "unit_id": self.unit["id"],
        }
        self.client.request.side_effect = [{"slug": "soup"}]
        await self.server.call_tool(
            "update_recipe", {"slug": "soup", "ingredients": [reviewed]}
        )
        row = self.client.request.call_args.kwargs["json"]["recipeIngredient"][0]
        self.assertEqual(row["food"]["id"], self.food["id"])
        self.assertEqual(row["unit"]["id"], self.unit["id"])

    async def test_count_and_measurement_cannot_compete(self):
        self.foods.append({"id": str(uuid4()), "name": "Cup chickpeas"})
        item = await self.raw_review("2 cup chickpeas", unit=self.unit)
        self.assertEqual(len(item["candidates"]["food"]), 2)
        await self.raw_review("2 cup chickpeas", food=self.foods[-1])

    async def test_numeric_food_name_competes_with_count_before_writing(self):
        self.food["name"] = "Spice powder"
        self.other["name"] = "5 spice powder"
        line = "5 spice powder"
        for create, food in ((True, self.food), (False, self.other)):
            with self.subTest(create=create):
                item = await self.raw_review(line, create=create, food=food, quantity=5)
                self.assertIn("ambiguous_food", item["issues"])
                self.assertNotIn("food_id", item["ingredient"])
                self.assertCountEqual(
                    [c["id"] for c in item["candidates"]["food"]],
                    [self.food["id"], self.other["id"]],
                )

        reviewed = {"original_text": line, "food_id": self.other["id"]}
        self.client.request.reset_mock()
        self.client.request.side_effect = [{"slug": "soup"}]
        await self.server.call_tool(
            "update_recipe", {"slug": "soup", "ingredients": [reviewed]}
        )
        self.client.request.assert_called_once()
        row = self.client.request.call_args.kwargs["json"]["recipeIngredient"][0]
        self.assertEqual(row["food"]["id"], self.other["id"])
        self.assertNotIn("quantity", row)

    async def test_numeric_food_name_alone_does_not_verify_quantity(self):
        self.food["name"] = "5 spice powder"
        item = await self.raw_review("5 spice powder", quantity=5)
        self.assertNotIn("food_id", item["ingredient"])
        self.assertEqual(item["candidates"]["food"][0]["id"], self.food["id"])

    async def test_numeric_food_and_unit_aliases_compete_with_measurement(self):
        self.other["aliases"] = [{"name": "2.5 c Garbanzo beans"}]
        self.units.append(
            {"id": str(uuid4()), "name": "Scoop", "aliases": [{"name": "2.5 c"}]}
        )
        item = await self.raw_review(
            " 2.5  C garbanzo beans ", quantity=2.5, unit=self.unit
        )
        for kind, rows in (("food", self.foods), ("unit", self.units)):
            self.assertIn("ambiguous_" + kind, item["issues"])
            self.assertNotIn(kind + "_id", item["ingredient"])
            self.assertCountEqual(
                [c["id"] for c in item["candidates"][kind]], [r["id"] for r in rows]
            )

    async def test_exact_aliases_and_unitless_counts_at_threshold(self):
        lines = ["2 chickpeas", " 2  C  garbanzo BEANS ", "chickpea"]
        self.client.request.return_value = [
            {
                "ingredient": {"food": self.food, **fields},
                "confidence": {"average": 0.85},
            }
            for fields in ({"quantity": 2}, {"quantity": 2, "unit": self.unit}, {})
        ]
        _, report = await self.server.call_tool(
            "parse_ingredients", {"ingredients": lines}
        )
        self.assertEqual(report["status"], "ready")
        rows = [i["ingredient"] for i in report["items"]]
        self.assertEqual([r["food_id"] for r in rows], [self.food["id"]] * 3)
        self.assertEqual(
            [r.get("unit_id") for r in rows], [None, self.unit["id"], None]
        )

    async def test_parser_alternative_is_not_an_explicit_reviewed_id(self):
        for line, key in (
            ("2 chickpeas or lentls", "substituteFoodId"),
            ("2 chickpeas", "substitute_food_id"),
        ):
            with self.subTest(line=line):
                item = await self.raw_review(
                    line, substitutions=[{key: self.other["id"], "note": "optional"}]
                )
                self.assertEqual(
                    item["ingredient"]["substitutions"], [{"note": "optional"}]
                )
                self.assertEqual(
                    item["candidates"]["substitutions"][0]["id"], self.other["id"]
                )

    async def test_ambiguous_alternative_reports_both_ids(self):
        self.food["aliases"].append({"name": "lentils"})
        item = await self.raw_review(
            "2 chickpeas or lentils",
            substitutions=[{"substituteFoodId": self.other["id"]}],
        )
        self.assertCountEqual(
            [c["id"] for c in item["candidates"]["substitutions"]],
            [self.food["id"], self.other["id"]],
        )
        self.assertFalse(
            any(s.get("food_id") for s in item["ingredient"]["substitutions"])
        )

    async def test_alternative_suffix_competes_with_whole_food_alias(self):
        self.food["aliases"].append({"name": "chickpeas or lentils"})
        item = await self.raw_review(
            "2 chickpeas or lentils",
            substitutions=[{"substituteFoodId": self.other["id"]}],
        )
        self.assertEqual(item["candidates"]["substitutions"][0]["id"], self.other["id"])

    async def update_food(self, **fields):
        self.client.request.reset_mock()
        self.client.request.return_value = self.food
        await self.server.call_tool(
            "update_food", {"item_id": self.food["id"], "fields": fields}
        )
        self.assertEqual(
            self.client.request.call_args.args, ("PUT", "/api/foods/" + self.food["id"])
        )
        return self.client.request.call_args.kwargs["json"]

    async def test_replacement_keeps_both_id_spellings_and_note_only_rows(self):
        third = {"id": str(uuid4()), "name": "Peas"}
        self.foods.append(third)
        note = {"note": "omit"}
        alt = {"substituteFoodId": third["id"]}
        payload = await self.update_food(
            substitutions=[
                {"substitute_food_id": self.other["id"], "note": "soaked"},
                alt,
                note,
                note,
            ]
        )
        self.assertEqual(
            payload["substitutions"],
            [{"substituteFoodId": self.other["id"], "note": "soaked"}, alt, note, note],
        )
        cleared = await self.update_food(substitutions=[])
        self.assertEqual(cleared["substitutions"], [])

    async def test_omitted_substitutions_preserve_ids_and_notes_not_joins(self):
        for key in ("substitute_food_id", "substituteFoodId"):
            with self.subTest(key=key):
                self.food["substitutions"] = [
                    {
                        key: self.other["id"],
                        "substituteFood": self.other,
                        "note": "soaked",
                    },
                    {"note": "omit"},
                ]
                payload = await self.update_food(description="legume")
                self.assertEqual(payload["id"], self.food["id"])
                self.assertEqual(
                    payload["substitutions"],
                    [
                        {"substituteFoodId": self.other["id"], "note": "soaked"},
                        {"note": "omit"},
                    ],
                )

    async def test_invalid_replacements_never_put(self):
        uid = self.other["id"]
        for rows in (
            [{"substitute_food_id": uid, "substituteFoodId": str(uuid4())}],
            [{"food_id": uid, "note": "not a note-only row"}],
            [{"substituteFoodID": uid}],
            [{"substituteFood": self.other, "note": "missing ID"}],
            [{"substituteFoodId": uid}, {"substitute_food_id": uid}],
            [{"substitute_food_id": str(uuid4()), "note": "stale"}],
            [{"substituteFoodId": self.food["id"]}],
            [{"substitute_food_id": "", "note": "empty ID"}],
            [{"note": " "}],
            [{"note": 1}],
            ["omit"],
            {},
            None,
        ):
            with self.subTest(rows=rows):
                with self.assertRaises(ToolError):
                    await self.update_food(substitutions=rows)
                self.client.request.assert_called_once_with(
                    "GET", "/api/foods/" + self.food["id"]
                )
