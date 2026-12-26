import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mealie.imports import ImportRejected, classify_import, looks_structured


class ImportRoutingTest(unittest.TestCase):
    def test_url_does_not_require_ai(self):
        self.assertEqual(classify_import("https://example.com/soup", None), "url")

    def test_html_and_json_do_not_require_ai(self):
        self.assertEqual(classify_import(None, "<html><script type='application/ld+json'>"), "html")
        self.assertEqual(classify_import(None, '{"@type": "Recipe"}'), "html")
        self.assertTrue(looks_structured("<article>recipe</article>"))

    def test_prose_is_rejected(self):
        with self.assertRaises(ImportRejected) as caught:
            classify_import(None, "Chop the onions and simmer for 20 minutes.")
        self.assertIn("import_recipe_with_ai", str(caught.exception))
        self.assertIn("create_recipe", str(caught.exception))

    def test_url_plus_prose_is_rejected(self):
        with self.assertRaises(ImportRejected):
            classify_import("https://example.com/soup", "Just some notes")

    def test_empty_is_rejected(self):
        with self.assertRaises(ImportRejected):
            classify_import(None, "   ")
