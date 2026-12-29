"""Choose a non-AI Mealie importer. Prose is rejected, never sent to a model."""

from __future__ import annotations

import json
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit


class ImportRejected(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def http_url(url: str) -> str:
    url = url.strip()
    try:
        parts = urlsplit(url)
        if (
            parts.scheme in {"http", "https"}
            and parts.hostname
            and parts.username is None
            and parts.port != 0
            and not any(c.isspace() or c == "\\" for c in url)
        ):
            return url
    except ValueError:
        pass
    raise ImportRejected("Provide an HTTP(S) URL without embedded credentials")


def valid_slug(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value not in {".", ".."}
        and all(c.isalnum() or c in "-_." for c in value)
    )


def looks_structured(text: str) -> bool:
    stripped = text.lstrip()
    if not stripped:
        return False
    if stripped[0] in "{[<":
        return True
    sample = stripped[:800].lower()
    return "schema.org" in sample or "<html" in sample or "ld+json" in sample


def classify_import(url: str | None, text: str | None) -> str:
    """Return ``url`` or ``html``. Raise ImportRejected for prose or empty input.

    Neither result calls Mealie's AI importer.
    """
    url = url.strip() if url else None
    text = text if text and text.strip() else None
    if text and looks_structured(text):
        return "html"
    if url and not text:
        return "url"
    if text and not url:
        raise ImportRejected(
            "This text is not HTML, JSON, or a Mealie export. "
            "import_recipe does not use AI. Call import_recipe_with_ai, "
            "or create_recipe with structured fields."
        )
    if url and text:
        raise ImportRejected(
            "The accompanying text is not HTML or JSON. "
            "import_recipe will not send it to AI. Pass only the URL to try "
            "the scraper, or call import_recipe_with_ai."
        )
    raise ImportRejected("Provide a URL or HTML, JSON, or a Mealie export.")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ImportRejected("Duplicate JSON field")
    return obj


def _parse_json(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as exc:
        raise ImportRejected("Invalid recipe JSON or JSON-LD") from exc


class _JsonLd(HTMLParser):
    """Collect only inline JSON-LD. Never evaluate scripts or resolve links."""

    def __init__(self):
        super().__init__()
        self.documents: list[Any] = []
        self.parts: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            mime = (dict(attrs).get("type") or "").partition(";")[0]
            if mime.strip().lower() == "application/ld+json":
                self.parts = []

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.parts is not None:
            self.documents.append(_parse_json("".join(self.parts)))
            self.parts = None


def read_document(source: Any) -> Any:
    # FastMCP sometimes decodes JSON arguments before calling the tool.
    if isinstance(source, str):
        if len(source) > 4_000_000:
            raise ImportRejected("Recipe document too large")
        if source.lstrip().startswith("<"):
            parser = _JsonLd()
            parser.feed(source)
            parser.close()
            if parser.parts is not None:
                raise ImportRejected("Unclosed JSON-LD script")
            source = parser.documents
        else:
            source = _parse_json(source)
    # Reject non-finite numbers even where a later conversion would turn
    # them into strings or discard the field.
    if len(json.dumps(source, ensure_ascii=False, allow_nan=False)) > 4_000_000:
        raise ImportRejected("Recipe document too large")
    return source


def schema_types(item: dict, *, strict: bool = True) -> set[str]:
    types = item.get("@type", [])
    if not isinstance(types, list):
        types = [types]
    if strict and not all(isinstance(t, str) for t in types):
        raise ImportRejected("Invalid JSON-LD type")
    return {
        t.casefold()
        .removeprefix("https://schema.org/")
        .removeprefix("http://schema.org/")
        for t in types
        if isinstance(t, str)
    }


# Only these native paths can contain opaque extras or ingredient links.
# Identically named fields inside a search result have no special meaning.
_NATIVE_CHILDREN = {
    ("draft", "recipeIngredient"): "ingredient",
    ("draft", "recipe_ingredient"): "ingredient",
    ("ingredient", "food"): "catalog",
    ("ingredient", "unit"): "catalog",
    ("ingredient", "substitutions"): "substitution",
    ("substitution", "substituteFood"): "catalog",
    ("substitution", "substitute_food"): "catalog",
}


def reject_embedded_recipes(source: dict) -> None:
    """The native draft already counts as one recipe. Look only for explicit
    Recipe types, without imposing JSON-LD validation on native fields.
    """
    pending: list[tuple[Any, str]] = [(source, "draft")]
    while pending:
        item, kind = pending.pop()
        if isinstance(item, list):
            pending.extend((v, kind) for v in item if isinstance(v, (dict, list)))
            continue
        if item is not source and "recipe" in schema_types(item, strict=False):
            raise ImportRejected("Multiple recipes found; provide just one")
        for key, child in item.items():
            if key == "@context" or not isinstance(child, (dict, list)):
                continue
            if key == "extras" and kind in ("draft", "catalog"):
                continue
            if (
                kind == "ingredient"
                and key in ("referencedRecipe", "referenced_recipe")
                and isinstance(child, dict)
                and child.get("id")
            ):
                continue
            pending.append((child, _NATIVE_CHILDREN.get((kind, key), "other")))


def select_recipe(source: Any) -> dict:
    """Select exactly one Recipe, without loading any JSON-LD context."""
    found = None
    # Document, graph and mainEntity arrays require objects. Ordinary property
    # arrays (e.g. ingredients) can mix scalars with nested objects.
    pending = [(source, "https://schema.org", True)]
    while pending:
        item, context, require_object = pending.pop()
        if isinstance(item, list):
            pending.extend(
                (node, context, require_object)
                for node in item
                if require_object or isinstance(node, (dict, list))
            )
            continue
        if not isinstance(item, dict):
            raise ImportRejected("Expected a JSON-LD object")
        context = item.get("@context", context)
        for key, child in item.items():
            if key == "@context":
                continue
            if key == "@graph" or isinstance(child, (dict, list)):
                pending.append((child, context, key in ("@graph", "mainEntity")))
        if "recipe" not in schema_types(item):
            continue
        if not isinstance(context, str) or context.rstrip("/") not in (
            "http://schema.org",
            "https://schema.org",
        ):
            raise ImportRejected("Unsupported Recipe context")
        if found is not None:
            raise ImportRejected("Multiple recipes found; provide just one")
        found = item
    if found is None:
        raise ImportRejected("No schema.org Recipe found; nothing saved")
    return found
