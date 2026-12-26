"""Choose a non-AI Mealie importer. Prose is rejected, never sent to a model."""

from __future__ import annotations


class ImportRejected(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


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
