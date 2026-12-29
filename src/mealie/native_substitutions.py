"""Check native recipe alternatives without rewriting the archive or the catalog."""

from __future__ import annotations

import re
import zlib
from io import BytesIO
from typing import Any
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from .client import MealieClient, MealieError
from .imports import ImportRejected, read_document, reject_embedded_recipes
from .ingredients import catalog

_MAX_JSON = 4_000_000
_REFERENCE_UUID = re.compile(
    r"[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
    re.ASCII | re.IGNORECASE,
)
_FIELDS = {
    "substituteFoodId",
    "substitute_food_id",
    "substituteFood",
    "substitute_food",
    "note",
}

type Alternatives = list[tuple[str | None, str | None]]
type Expected = dict[int, tuple[str | None, Alternatives]]


def _document(content: bytes) -> dict:
    # Mealie reads any *.json by name, including <slug>.json. Never choose
    # between multiple candidates, even when two entries have the same name.
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 100 or sum(e.file_size for e in entries) > 100 * 1024**2:
                raise ImportRejected("Recipe archive too large")
            documents = [e for e in entries if e.filename.lower().endswith(".json")]
            if len(documents) != 1 or not documents[0].filename.endswith(".json"):
                raise ImportRejected("Expected one Mealie JSON document in archive")
            member = documents[0]
            if member.file_size > _MAX_JSON:
                raise ImportRejected("Recipe document too large")
            if member.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ImportRejected("Unsupported recipe archive compression")
            with archive.open(member) as stream:
                data = stream.read(_MAX_JSON + 1)
            if len(data) != member.file_size:
                raise ImportRejected("Invalid recipe document size")
        if not data.lstrip().startswith(b"{"):
            raise ImportRejected("Expected a Mealie JSON object in archive")
        document = read_document(data.decode("utf-8"))
    except (BadZipFile, EOFError, OSError, RuntimeError, ValueError, zlib.error):
        # ZIP, decompression and decoder errors can contain input data.
        raise ImportRejected("Invalid Mealie recipe archive") from None
    if (
        not isinstance(document, dict)
        or not isinstance(document.get("name"), str)
        or not document["name"].strip()
    ):
        raise ImportRejected("Expected a Mealie recipe object in archive")
    # Direct ZIP uploads bypass recipe_archive's native JSON classification.
    reject_embedded_recipes(document)
    return document


def _alias(obj: dict, camel: str, snake: str, default: Any = None) -> Any:
    if camel in obj and snake in obj:
        raise ImportRejected("Conflicting Mealie field aliases")
    return obj.get(camel, obj.get(snake, default))


def _food_id(value: Any) -> str:
    if isinstance(value, str):
        try:
            uid = UUID(value)
        except ValueError:
            pass
        else:
            if uid.version == 4 and value.lower() in (str(uid), uid.hex):
                return str(uid)
    raise ImportRejected("Invalid substitute food ID")


def _alternatives(row: dict) -> Alternatives:
    choices = row.get("substitutions", [])
    if not isinstance(choices, list):
        raise ImportRejected("Expected a list of ingredient substitutions")
    seen = set()
    pairs = []
    for choice in choices:
        if not isinstance(choice, dict) or choice.keys() - _FIELDS:
            raise ImportRejected("Unsupported ingredient substitution fields")
        uid = _alias(choice, "substituteFoodId", "substitute_food_id")
        if uid is not None:
            uid = _food_id(uid)
            if uid in seen:
                raise ImportRejected("Duplicate substitute food ID on ingredient")
            seen.add(uid)
        # Native exports may include the joined food summary. It is not a link.
        joined = _alias(choice, "substituteFood", "substitute_food")
        if joined is not None and (
            not isinstance(joined, dict) or _food_id(joined.get("id")) != uid
        ):
            raise ImportRejected("Joined substitute food requires a matching ID")
        note = choice.get("note")
        if note is not None and not isinstance(note, str):
            raise ImportRejected("Substitution note must be text")
        note = (note or "").strip() or None
        if not uid and not note:
            raise ImportRejected("A substitution requires a food ID or a note")
        pairs.append((uid, note))
    return pairs


def preflight(client: MealieClient, content: bytes) -> Expected:
    """Snapshot the ordered alternatives on each ingredient before posting."""
    rows = _alias(_document(content), "recipeIngredient", "recipe_ingredient", [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ImportRejected("Expected a list of Mealie ingredient objects")
    expected = {}
    ids = set()
    for index, row in enumerate(rows):
        if pairs := _alternatives(row):
            expected[index] = (_alias(row, "referenceId", "reference_id"), pairs)
            ids.update(uid for uid, _ in pairs if uid is not None)
    if ids:
        try:
            foods = {item["id"] for item in catalog(client, "/api/foods")}
        except (MealieError, ValueError, TypeError, KeyError, AttributeError, OSError):
            raise ImportRejected(
                "Could not verify substitute foods; nothing saved"
            ) from None
        if ids - foods:
            raise ImportRejected(
                "Unknown substitute food ID in destination; nothing saved"
            )
    return expected


def _same_reference(source: object, saved: object) -> bool:
    if source is None:
        return True  # Without a source reference, compare by position only.
    if not isinstance(source, str) or not isinstance(saved, str):
        return False
    if source == saved:
        return True  # Includes exact legacy string matches.
    # UUID() alone accepts misplaced hyphens.
    if not _REFERENCE_UUID.fullmatch(source) or not _REFERENCE_UUID.fullmatch(saved):
        return False
    return UUID(source) == UUID(saved)


def changed_substitutions(expected: Expected, rows: list) -> set[int]:
    """Compare by source position and, where supplied, ingredient reference."""
    changed = set()
    for index, (reference, pairs) in expected.items():
        if index >= len(rows) or not isinstance(rows[index], dict):
            changed.add(index)
            continue
        row = rows[index]
        try:
            saved_ref = _alias(row, "referenceId", "reference_id")
            if not _same_reference(reference, saved_ref) or pairs != _alternatives(row):
                changed.add(index)
        except ImportRejected:
            changed.add(index)
    return changed
