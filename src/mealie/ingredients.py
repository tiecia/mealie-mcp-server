"""Resolve ingredient lines without writing recipes or changing the shared catalog."""

from __future__ import annotations

from math import ceil
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .client import MealieClient


class Substitution(BaseModel):
    """A saved alternative food, a free-text suggestion, or both."""

    model_config = ConfigDict(extra="forbid")
    food_id: UUID | None = None
    note: str | None = None


class Ingredient(BaseModel):
    """A reviewed row. Use saved IDs or exact names, or explicitly pass just a note."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    food_id: UUID | None = None
    unit_id: UUID | None = None
    food: str | None = None
    unit: str | None = None
    quantity: float | None = None
    note: str | None = None
    title: str | None = None
    original_text: str | None = None
    substitutions: list[Substitution] | None = None
    reference_id: UUID | None = Field(
        None, description="Retain the existing line's referenceId when editing it"
    )


def normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def names(item: dict) -> set[str]:
    values = [
        item.get(k)
        for k in ("name", "pluralName", "abbreviation", "pluralAbbreviation")
    ]
    values.extend(a["name"] for a in item.get("aliases") or [])
    return {normalize(v) for v in values if v and v.strip()}


def catalog(client: MealieClient, path: str, **filters: Any) -> list[dict]:
    """Read all pages so an exact alias on another page cannot be missed."""
    rows: dict[str, dict] = {}
    total = None
    for page in range(1, 101):
        data = client.page(path, page=page, per_page=250, **filters)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("items"), list)
            or type(data.get("total")) is not int
        ):
            raise ValueError("Incomplete ingredient catalog")
        if total is not None and total != data["total"]:
            break
        total = data["total"]
        for item in data["items"]:
            if not item.get("name") or not item.get("id") or item["id"] in rows:
                raise ValueError("Invalid or changing ingredient catalog")
            rows[item["id"]] = item
        if len(rows) == total:
            return list(rows.values())
        if not data["items"] or len(rows) > total:
            break
    raise ValueError("Incomplete ingredient catalog; retry the lookup before writing")


def search_catalog(
    client: MealieClient,
    path: str,
    search: str,
    page: int | None,
    per_page: int | None,
    **filters: Any,
) -> dict:
    query = normalize(search)
    found = [
        row
        for row in catalog(client, path, **filters)
        if any(query in n for n in names(row))
    ]
    number = 1 if page is None else page
    count = 50 if per_page is None else per_page
    if number < 1 or (count < 1 and count != -1):
        raise ValueError("Use a positive page and per_page, or per_page=-1")
    size = max(1, len(found)) if count == -1 else count
    return {
        "page": number,
        "per_page": count,
        "total": len(found),
        "total_pages": ceil(len(found) / size),
        "items": found[(number - 1) * size : number * size],
    }


def append_aliases(current: dict, additions: list[str]) -> list[dict]:
    aliases = list(current.get("aliases") or [])
    seen = names(current)
    for value in additions:
        name = value.strip()
        if not name:
            raise ValueError("Alias cannot be blank")
        if normalize(name) not in seen:
            aliases.append({"name": name})
            seen.add(normalize(name))
    return aliases


class Resolver:
    """Per-request snapshots only. Never infer equivalence from a substring match."""

    def __init__(self, client: MealieClient):
        self.client = client
        self.cache: dict[str, dict[str, dict]] = {}
        self.forms: dict[str, dict[str, list[dict]]] = {}

    def _forms(self, kind: str) -> dict[str, list[dict]]:
        # Unlike Mealie's parser, retain every owner of a shared alias.
        if kind not in self.forms:
            rows = catalog(self.client, f"/api/{kind}s")
            self.cache[kind] = {row["id"]: row for row in rows}
            forms: dict[str, list[dict]] = {}
            for row in rows:
                for name in names(row):
                    forms.setdefault(name, []).append(row)
            self.forms[kind] = forms
        return self.forms[kind]

    def lookup(
        self, kind: str, uid: str | None, name: str | None
    ) -> tuple[dict | None, list[dict], str | None]:
        if not uid and not name:
            return None, [], None
        key = normalize(name or "")
        exact = self._forms(kind).get(key, [])
        rows = self.cache[kind]
        if uid:
            item = rows.get(uid)
            if item and (not key or item in exact):
                return item, [], None
            reason = "invalid_" + kind + "_id"
        else:
            if len(exact) == 1:
                return exact[0], [], None
            reason = ("ambiguous_" if exact else "unknown_") + kind
        possible = exact or [
            v
            for v in rows.values()
            if key and any(key in n or n in key for n in names(v))
        ]
        return None, [{"id": v["id"], "name": v["name"]} for v in possible[:8]], reason

    def _source_matches(self, text: str) -> list[dict]:
        """All complete readings of [simple amount] [unit] food, not substrings."""
        matches = self._unit_food_matches(text)
        amount, _, rest = text.partition(" ")
        whole, _, fraction = amount.partition(".")
        if amount.isdecimal() or (whole.isdecimal() and fraction.isdecimal()):
            # A number inside a catalog name (e.g. "5 spice powder") is
            # evidence for review, not confirmation of a parsed quantity.
            for match in matches:
                match["numeric_name"] = True
            matches.extend(self._unit_food_matches(rest))
        return matches

    def _unit_food_matches(self, text: str) -> list[dict]:
        foods = self._forms("food")
        matches = []
        if text in foods:
            matches.append({"food": foods[text], "unit": []})
        if " " in text:
            for name, units in self._forms("unit").items():
                prefix = name + " "
                if text.startswith(prefix) and (food := foods.get(text[len(prefix) :])):
                    matches.append({"food": food, "unit": units})
        return matches

    def _check_raw(
        self, parsed: dict, data: dict, wire: dict, issues: list[str], candidates: dict
    ) -> None:
        # Parser names can be the canonical names of fuzzy matches. Check the
        # caller's text instead, including competing unitless/measurement splits.
        if not (data.get("food_id") or data.get("unit_id")):
            return
        text = normalize(data["original_text"])
        note = normalize(data.get("note", ""))
        if note:
            # A note can help find candidates, never authorize a write.
            issues.append("complex_ingredient")
            text = text.removesuffix(", " + note)
        matches = self._source_matches(text)
        for kind in ("food", "unit"):
            ident = kind + "_id"
            uid = data.get(ident)
            options = [row for match in matches for row in match[kind]]
            if not uid and not options:
                continue
            exact = (
                len(matches) == len(options) == 1
                and not matches[0].get("numeric_name")
                and options[0]["id"] == uid
            )
            if exact and not note:
                continue
            if not exact:
                ambiguous = len(matches) > 1 or len(options) > 1
                issues.append(("ambiguous_" if ambiguous else "unverified_") + kind)
            proposed = wire.pop(kind, None)
            if proposed:
                options.insert(0, proposed)
            # Preserve exact name-only suggestions in the review object, but
            # don't leave a parser-supplied ID on an unverified row.
            if not exact or (parsed.get(kind) or {}).get("id"):
                data.pop(ident, None)
                if proposed:
                    data.pop(kind)
            options.extend(candidates.get(kind, []))
            unique = {
                row["id"]: {"id": row["id"], "name": row["name"]} for row in options
            }
            candidates[kind] = list(unique.values())[:8]

    def _raw_substitutions(
        self, line: str, choices: list[dict], issues: list[str], candidates: dict
    ) -> list[dict]:
        # Alternative IDs can also be fuzzy. Always require review; retain an
        # exact, unique "or FOOD" suggestion only if the whole line can't also
        # be read as a single ingredient.
        text = normalize(line)
        parts = text.split(" or ")
        rows = []
        for index, sub in enumerate(choices):
            row = {"note": sub["note"]} if sub.get("note") else {}
            uid = sub.get("substituteFoodId") or sub.get("substitute_food_id")
            if uid:
                forms = self._forms("food")
                exact = forms.get(parts[1], []) if len(parts) == 2 and not index else []
                item = self.cache["food"].get(uid, {"id": uid, "name": None})
                options = {food["id"]: food for food in [item, *exact[:8]]}
                candidates.setdefault("substitutions", []).extend(
                    {"index": index, "id": food["id"], "name": food["name"]}
                    for food in options.values()
                )
                if (
                    len(exact) == 1
                    and exact[0]["id"] == uid
                    and not self._source_matches(text)
                ):
                    issues.append("review_substitute_food_id")
                    row["food_id"] = uid
                else:
                    issues.append("unverified_substitute_food_id")
                    if not row:
                        continue
            rows.append(row)
        return rows

    def _substitutions(self, choices: list[dict], issues: list[str]) -> list[dict]:
        # The backend silently drops missing and duplicate substitute IDs.
        seen = set()
        rows = []
        for choice in choices:
            uid = choice.get("food_id")
            note = (choice.get("note") or "").strip()
            if not uid and not note:
                issues.append("empty_substitution")
                continue
            item = {"note": note} if note else {}
            if uid:
                if uid in seen or not self.lookup("food", uid, None)[0]:
                    issues.append("invalid_substitute_food_id")
                    continue
                seen.add(uid)
                item["substituteFoodId"] = uid
            rows.append(item)
        return rows

    def prepare(
        self, lines: list[str | Ingredient], parser: str = "nlp"
    ) -> tuple[dict, list[dict]]:
        if parser not in ("nlp", "brute"):
            raise ValueError("parser must be nlp or brute")
        raw = [v for v in lines if isinstance(v, str)]
        if any(not line.strip() for line in raw):
            raise ValueError("Ingredient lines cannot be blank")
        parsed = (
            self.client.request(
                "POST",
                "/api/parser/ingredients",
                json={"parser": parser, "ingredients": raw},
            )
            if raw
            else []
        )
        if not isinstance(parsed, list) or len(parsed) != len(raw):
            raise ValueError("Parser result did not match input; no recipe written")
        answers = iter(parsed)
        items = []
        payload = []
        refs = set()
        for index, line in enumerate(lines):
            issues = []
            candidates = {}
            confidence = {}
            if isinstance(line, str):
                answer = next(answers)
                row = answer.get("ingredient") or {}
                confidence = answer.get("confidence") or {}
                score = confidence.get("average")
                if score is None or score < 0.85:
                    issues.append("low_confidence")
                data = {
                    k: row[k]
                    for k in ("quantity", "note", "title")
                    if row.get(k) is not None
                }
                data["original_text"] = line
                if row.get("substitutions"):
                    data["substitutions"] = self._raw_substitutions(
                        line, row["substitutions"], issues, candidates
                    )
                for kind in ("food", "unit"):
                    ref = row.get(kind) or {}
                    if ref.get("id"):
                        data[kind + "_id"] = ref["id"]
                    if ref.get("name"):
                        data[kind] = ref["name"]
                if not data.get("food") and not data.get("food_id"):
                    issues.append("missing_food")
            else:
                data = line.model_dump(mode="json", exclude_none=True)
                # Only an explicitly unmeasured text row can omit a food.
                has_food = data.get("food_id") or data.get("food", "").strip()
                note_only = data.get("note", "").strip() and not any(
                    k in data for k in ("quantity", "unit", "unit_id")
                )
                if not has_food and not note_only:
                    issues.append("missing_food")
            wire = {k: data[k] for k in ("quantity", "note", "title") if k in data}
            if "original_text" in data:
                wire["originalText"] = data["original_text"]
            if "reference_id" in data:
                if data["reference_id"] in refs:
                    raise ValueError("Ingredient reference IDs must be unique")
                refs.add(data["reference_id"])
                wire["referenceId"] = data["reference_id"]
            for kind in ("food", "unit"):
                ident = kind + "_id"
                item, options, reason = self.lookup(
                    kind, data.get(ident), data.get(kind)
                )
                if reason:
                    issues.append(reason)
                    candidates[kind] = options
                elif item:
                    data[ident] = item["id"]
                    data[kind] = item["name"]
                    wire[kind] = {"id": item["id"], "name": item["name"]}
            if isinstance(line, str):
                self._check_raw(row, data, wire, issues, candidates)
            if data.get("substitutions"):
                wire["substitutions"] = self._substitutions(
                    data["substitutions"], issues
                )
            items.append(
                {
                    "index": index,
                    "input": data.get("original_text") or data.get("note"),
                    "ingredient": data,
                    "confidence": confidence,
                    "issues": issues,
                    "candidates": candidates,
                }
            )
            payload.append(wire)
        unresolved = [row["index"] for row in items if row["issues"]]
        return {
            "status": "needs_resolution" if unresolved else "ready",
            "saved": False,
            "items": items,
            "unresolved": unresolved,
        }, payload
