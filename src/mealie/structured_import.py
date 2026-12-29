"""Build a Mealie RecipeDraft archive from structured data, without any I/O."""

from __future__ import annotations

import json
import re
from html import unescape
from io import BytesIO
from typing import Any
from unicodedata import decimal
from zipfile import ZipFile, ZipInfo

from .imports import (
    ImportRejected,
    http_url,
    read_document,
    reject_embedded_recipes,
    schema_types,
    select_recipe,
    valid_slug,
)


def _items(value: Any) -> list:
    return value if isinstance(value, list) else [value]


def _text(value: Any) -> str:
    text = unescape(value).strip() if isinstance(value, str) else ""
    if not text:
        raise ImportRejected("Expected non-empty recipe text")
    return text


def _scalar(value: Any) -> str:
    return str(value) if type(value) in (int, float) else _text(value)


def _link(value: Any) -> str | None:
    for item in _items(value):
        if isinstance(item, dict):
            item = item.get("url") or item.get("contentUrl") or item.get("@id")
        if isinstance(item, str):
            try:
                return http_url(item)
            except ImportRejected:
                continue
    return None


def _seconds(value: str) -> int | None:
    # Match the scraper's units: bare numbers are minutes; the Draft's
    # structured durations are integer seconds. Keep free-form times as text.
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        seconds = float(value) * 60
    elif match := re.fullmatch(
        r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value, re.IGNORECASE
    ):
        days, hours, minutes, secs = map(float, match.groups("0"))
        seconds = ((days * 24 + hours) * 60 + minutes) * 60 + secs
    else:
        return None
    return round(seconds) if 1 <= seconds <= 2**31 - 1 else None


def _ingredient(line: Any) -> str:
    if isinstance(line, dict) and "propertyvalue" in schema_types(line):
        # Same unparsed quantity/unit/name order as recipe_scrapers. Do not
        # manufacture a food or unit link from the web page.
        parts = [line.get("value"), line.get("unitText") or line.get("unitCode")]
        return " ".join(
            [_scalar(p) for p in parts if p not in (None, "")]
            + [_text(line.get("name"))]
        )
    return _text(line)


def _instructions(value: Any, depth: int = 0) -> list[dict]:
    if depth > 12:
        raise ImportRejected("Recipe instructions are nested too deeply")
    steps = []
    for item in _items(value):
        if isinstance(item, str):
            steps.append({"text": _text(item)})
            continue
        if isinstance(item, list) and item:
            steps.extend(_instructions(item, depth + 1))
            continue
        if not isinstance(item, dict):
            raise ImportRejected("Invalid recipe instruction")
        types = schema_types(item)
        if types and not types & {
            "howtosection",
            "howtostep",
            "howtodirection",
            "howtotip",
            "itemlist",
            "listitem",
        }:
            raise ImportRejected("Unsupported instruction type")
        children = item.keys() & {"itemListElement", "item"}
        if children:
            if len(children) != 1 or item.get("text"):
                raise ImportRejected("Ambiguous recipe instruction")
            nested = _instructions(item[children.pop()], depth + 1)
            if not nested:
                raise ImportRejected("Empty instruction section")
            # Mealie stores the section heading on the first step, and the
            # step's own heading as its summary.
            if item.get("name"):
                title = _text(item["name"])
                if nested[0].get("title"):
                    title += " / " + nested[0]["title"]
                nested[0]["title"] = title
            steps.extend(nested)
            continue
        step: dict[str, Any] = {"text": _text(item.get("text"))}
        if item.get("title"):
            step["title"] = _text(item["title"])
        if summary := item.get("summary") or item.get("name"):
            step["summary"] = _text(summary)
        if item.get("duration") is not None:
            duration = _seconds(_scalar(item["duration"]))
            if not duration:
                raise ImportRejected("Invalid step duration")
            step["durationSeconds"] = duration
        steps.append(step)
    return steps


def _yield(value: Any) -> dict:
    result = {}
    for entry in _items(value):
        text = _scalar(entry)
        match = re.fullmatch(r"(\d+(?:\.\d+)?)(?:\s+([^\d\W].*))?", text)
        if match and (match[2] or "").casefold() in (
            "",
            "serving",
            "servings",
            "people",
        ):
            count = float(match[1])
            if result.setdefault("recipeServings", count) != count:
                raise ImportRejected("Conflicting serving counts")
        elif "recipeYield" in result:
            raise ImportRejected("Ambiguous recipe yield")
        elif match:
            result.update(recipeYieldQuantity=float(match[1]), recipeYield=match[2])
        else:
            result["recipeYield"] = text
    return result


def _organizers(value: Any) -> list[dict]:
    names = {}
    for item in _items(value):
        for part in _text(item).split(","):
            if name := part.strip():
                names.setdefault(name.casefold(), {"name": name})
    return list(names.values())


_NUTRIENTS = {
    "calories",
    "carbohydrateContent",
    "cholesterolContent",
    "fatContent",
    "fiberContent",
    "proteinContent",
    "saturatedFatContent",
    "sodiumContent",
    "sugarContent",
    "transFatContent",
    "unsaturatedFatContent",
}


def _nutrition(value: Any, extras: dict) -> dict:
    if not isinstance(value, dict):
        raise ImportRejected("Expected a nutrition object")
    result = {}
    for key, raw in value.items():
        if raw is None or raw == "" or key.startswith("@"):
            continue
        if key == "servingSize":
            extras[key] = _scalar(raw)
        if key not in _NUTRIENTS:
            continue
        text = _scalar(raw)
        # Match the decimal digits accepted by float, not compatibility glyphs.
        normalized = text
        if not text.isascii():
            normalized = "".join(str(decimal(c)) if c.isdecimal() else c for c in text)
        # A nonzero thousands group could also be a decimal comma. Never guess.
        if re.match(r"0*[1-9]\d{0,2},\d{3}(?!\d)", normalized):
            raise ImportRejected(
                f"Ambiguous nutrition value for {key}; omit grouping separators "
                "and use a decimal point for fractions."
            )
        # Mealie displays kcal, mg for sodium/cholesterol, and g otherwise.
        match = re.fullmatch(
            r"(\d+(?:[.,]\d+)?)\s*(mg|g|kcal|calories)?", normalized, re.IGNORECASE
        )
        if not match:
            result[key] = text
            continue
        number, unit = match[1].replace(",", "."), (match[2] or "").lower()
        if unit in ("mg", "g"):
            mg = key in ("sodiumContent", "cholesterolContent")
            if mg != (unit == "mg"):
                number = f"{float(number) * (1000 if mg else 0.001):g}"
        result[key] = number
    return result


def _schema_draft(recipe: dict, include_tags: bool, include_categories: bool) -> dict:
    # Never forward untrusted web data as a native export. Only map Recipe
    # fields, not IDs, settings, assets or nested food/unit objects.
    if recipe.keys() & {"recipe_ingredient", "recipe_instructions"}:
        raise ImportRejected("Mixed Mealie and schema.org fields")
    recipe = recipe.copy()
    for field, alias in (
        ("recipeIngredient", "ingredients"),
        ("recipeInstructions", "RecipeInstructions"),
        ("recipeYield", "yield"),
    ):
        if alias in recipe:
            if field in recipe and recipe[field] != recipe[alias]:
                raise ImportRejected("Conflicting schema.org recipe fields")
            recipe[field] = recipe[alias]
    lines = [_ingredient(line) for line in _items(recipe.get("recipeIngredient", []))]
    steps = _instructions(recipe.get("recipeInstructions", []))
    if not lines and not steps:
        raise ImportRejected("A recipe must contain ingredients or instructions")
    draft: dict[str, Any] = {
        "name": _text(recipe.get("name")),
        "recipeIngredient": [{"originalText": s, "note": s} for s in lines],
        "recipeInstructions": steps,
    }
    for key in ("url", "mainEntityOfPage", "@id"):
        if link := _link(recipe.get(key)):
            draft["orgURL"] = link
            break
    if recipe.get("description"):
        draft["description"] = _text(recipe["description"])
    if include_tags and recipe.get("keywords"):
        draft["tags"] = _organizers(recipe["keywords"])
    if include_categories and recipe.get("recipeCategory"):
        draft["recipeCategory"] = _organizers(recipe["recipeCategory"])
    if recipe.get("recipeYield") not in (None, ""):
        draft.update(_yield(recipe["recipeYield"]))
    for field in ("totalTime", "prepTime", "performTime"):
        raw = recipe.get(field)
        if field == "performTime" and raw in (None, ""):
            raw = recipe.get("cookTime")
        if raw not in (None, ""):
            text = _scalar(raw)
            if seconds := _seconds(text):
                draft[field + "Seconds"] = seconds
            else:
                draft[field] = text
    extras = {}
    for key in ("author", "recipeCuisine", "suitableForDiet"):
        if recipe.get(key):
            extras[key] = ", ".join(
                _text(item.get("name") or item.get("@id"))
                if isinstance(item, dict)
                else _text(item)
                for item in _items(recipe[key])
            )
    if recipe.get("nutrition") is not None:
        draft["nutrition"] = _nutrition(recipe["nutrition"], extras)
    if extras:
        draft["extras"] = extras
    if recipe.get("notes"):
        notes = []
        for note in _items(recipe["notes"]):
            if isinstance(note, str):
                note = {"text": note}
            if not isinstance(note, dict):
                raise ImportRejected("Invalid recipe note")
            notes.append(
                {
                    "text": _text(note.get("text")),
                    "title": _text(note.get("title") or "Note"),
                }
            )
        draft["notes"] = notes
    return draft


def _native_draft(recipe: dict, include_tags: bool, include_categories: bool) -> dict:
    """Preserve native references, substitutions, settings and other Draft fields.

    API JSON uses camelCase, ZIP exports snake_case. Mealie validates both, but
    if both spellings are present it silently ignores one of them.
    """
    _text(recipe.get("name"))
    if recipe.get("slug") and not valid_slug(recipe["slug"]):
        raise ImportRejected("Invalid recipe slug")
    draft = {
        k: v for k, v in recipe.items() if k not in {"image", "assets", "comments"}
    }
    if not include_tags:
        draft["tags"] = []
    if not include_categories:
        draft.pop("recipe_category", None)
        draft["recipeCategory"] = []
    for camel, snake in (
        ("recipeIngredient", "recipe_ingredient"),
        ("recipeInstructions", "recipe_instructions"),
        ("recipeCategory", "recipe_category"),
        ("orgURL", "org_url"),
    ):
        if camel in draft and snake in draft:
            raise ImportRejected("Conflicting Mealie field aliases")
    rows = draft.get("recipeIngredient", draft.get("recipe_ingredient", []))
    steps = draft.get("recipeInstructions", draft.get("recipe_instructions", []))
    if not isinstance(rows, list) or not isinstance(steps, list) or not (rows or steps):
        raise ImportRejected("Expected structured Mealie ingredients or instructions")
    for field in ("recipeCategory", "recipe_category", "tags", "tools"):
        organizers = draft.get(field, [])
        if not isinstance(organizers, list):
            raise ImportRejected("Expected a list of Mealie organizers")
        for item in organizers:
            _text(item.get("name") if isinstance(item, dict) else item)
    for row in rows:
        if not isinstance(row, dict):
            raise ImportRejected("Expected a Mealie ingredient object")
        if row.get("quantity") is not None and type(row["quantity"]) not in (
            int,
            float,
        ):
            raise ImportRejected("Expected a numeric ingredient quantity")
        substitutions = row.get("substitutions", [])
        if not isinstance(substitutions, list) or not all(
            isinstance(s, dict)
            and (
                s.get("note")
                or s.get("substituteFoodId")
                or s.get("substitute_food_id")
            )
            for s in substitutions
        ):
            raise ImportRejected("Invalid ingredient substitutions")
        for key in ("food", "unit"):
            if row.get(key) is not None:
                if not isinstance(row[key], dict):
                    raise ImportRejected("Expected a Mealie food or unit object")
                _text(row[key].get("name"))
        reference = row.get("referencedRecipe", row.get("referenced_recipe"))
        if reference is not None and (
            not isinstance(reference, dict) or not reference.get("id")
        ):
            raise ImportRejected("Expected a referenced recipe with an id")
        if not row.get("food") and not reference:
            _text(
                row.get("note") or row.get("originalText") or row.get("original_text")
            )
    for step in steps:
        if not isinstance(step, dict):
            raise ImportRejected("Expected a Mealie instruction object")
        _text(step.get("text"))
    return draft


def recipe_archive(
    source: Any,
    *,
    url: str | None,
    scraped: bool,
    include_tags: bool,
    include_categories: bool,
) -> tuple[bytes, str | None]:
    source = read_document(source)
    # Only a standalone, caller-supplied object with its own ingredients or
    # instructions can be native. An untyped wrapper may contain a Recipe.
    if (
        not scraped
        and isinstance(source, dict)
        and source.keys()
        & {
            "recipeIngredient",
            "recipeInstructions",
            "recipe_ingredient",
            "recipe_instructions",
        }
        and not source.keys() & {"@type", "@context", "@graph", "mainEntity"}
    ):
        reject_embedded_recipes(source)
        draft = _native_draft(source, include_tags, include_categories)
    else:
        source = select_recipe(source)
        draft = _schema_draft(source, include_tags, include_categories)
    if url:
        draft.pop("org_url", None)
        draft["orgURL"] = http_url(url)
    data = json.dumps(draft, ensure_ascii=False, allow_nan=False).encode()
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(ZipInfo("recipe.json"), data)
    return buffer.getvalue(), _link(source.get("image"))
