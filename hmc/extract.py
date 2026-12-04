"""The request Claude gets for each page image, and how its answer is parsed."""
from __future__ import annotations

import base64
import json
from pathlib import Path

from . import config

PROTEINS = ["none", "chicken", "other_poultry", "fish", "shellfish", "red_meat", "mixed"]
FLAGS = ["soy", "shellfish", "sunflower", "safflower", "eggplant", "cucumber", "almond",
         "beef", "pork", "lamb", "other_red_meat"]

RECIPE_SCHEMA = {
    "type": "object",
    "properties": {
        "printed_page": {"type": "string", "description": "Page number printed on the CURRENT page, or empty."},
        "recipes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "original_title": {"type": "string"},
                    "cuisine": {"type": "string"},
                    "course": {"type": "string"},
                    "occasions": {"type": "array", "items": {"type": "string"}},
                    "servings": {"type": "string"},
                    "total_time": {"type": "string"},
                    "ingredients": {"type": "array", "items": {"type": "string"}},
                    "steps": {"type": "array", "items": {"type": "string"}},
                    "notes": {"type": "string"},
                    "protein": {"type": "string", "enum": PROTEINS},
                    "vegetarian": {"type": "boolean"},
                    "allergen_flags": {"type": "array", "items": {"type": "string", "enum": FLAGS}},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "original_title", "cuisine", "course", "occasions", "servings", "total_time",
                             "ingredients", "steps", "notes", "protein", "vegetarian", "allergen_flags", "keywords"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["printed_page", "recipes"],
    "additionalProperties": False,
}

SYSTEM = """You digitize recipes from scanned cookbook pages for a home cooking assistant.

You get two images: the CURRENT page, then the NEXT page (only for finishing a recipe that runs over).
Extract every recipe that STARTS on the CURRENT page. Ignore a recipe that is already in progress at the
top of the CURRENT page: it was captured from the page before. If a recipe continues onto the NEXT page,
finish it from there. Return an empty list for pages with no recipe start (covers, contents, index,
introductions, glossaries).

For each recipe:
- title: the recipe name in English. original_title: the name as printed if it differs (e.g. French), else empty.
- ingredients: one string per ingredient line, exactly as printed, quantities included. Write fractions with
  Unicode characters (½, ¼, ⅓). Fix obvious scanning damage but never change a quantity or an ingredient.
  If the book gives ingredients inside the method instead of a list, pull them out into this list.
- steps: the method split into clear, numbered-order steps, in the author's words. Keep temperatures,
  times and pan sizes. Do not add steps of your own.
- notes: variations, serving suggestions and cross-references ("see page 45"), else empty.
- cuisine (e.g. French, Italian, American, Indian, Thai, Japanese, English), course (e.g. soup, main,
  side, salad, dessert, bread, sauce, breakfast, beverage, preserve), servings and total_time as printed or empty.
- occasions: fitting occasions such as weeknight, entertaining, holiday, Thanksgiving, Christmas, brunch,
  picnic, potluck, date night, summer, winter, comfort food, make-ahead.
- protein: the main protein. vegetarian: true only if there is no meat, poultry, fish or shellfish at all.
- allergen_flags: flag EVERY item below that the recipe contains or very likely contains, including in
  sub-ingredients (e.g. "oyster sauce" -> shellfish). Generic oils ("salad oil") are swapped separately,
  so flag sunflower/safflower only when they are named. Flags: soy, shellfish (crustaceans and molluscs, incl. squid/octopus),
  sunflower, safflower, eggplant, cucumber (incl. pickles), almond (incl. marzipan, amaretto, almond extract),
  beef (incl. veal, beef stock, suet), pork (incl. ham, bacon, lard, sausage, gelatin from pork), lamb (incl.
  mutton, goat), other_red_meat (venison, rabbit...). When unsure, flag it.
- keywords: main ingredients, techniques and other words a cook might search for (e.g. "roast", "one-pot",
  "gravy", "make-ahead", "spicy")."""


def image_block(path: Path) -> dict:
    data = base64.standard_b64encode(Path(path).read_bytes()).decode("ascii")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


def build_params(current: Path, nxt: Path | None, book_title: str) -> dict:
    content: list[dict] = [{"type": "text", "text": f"Book: {book_title}\nCURRENT page:"}, image_block(current)]
    if nxt is not None:
        content += [{"type": "text", "text": "NEXT page (for continuations only):"}, image_block(nxt)]
    else:
        content += [{"type": "text", "text": "(This is the last page of the file; there is no NEXT page.)"}]
    return {
        "model": config.EXTRACT_MODEL,
        "max_tokens": 16000,
        "system": SYSTEM,
        "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": RECIPE_SCHEMA}},
        "messages": [{"role": "user", "content": content}],
    }


class ExtractionError(Exception):
    pass


def parse_message(message) -> dict:
    """Turn a Messages API response into {'printed_page', 'recipes'} or raise ExtractionError."""
    if message.stop_reason == "refusal":
        raise ExtractionError("model declined this page")
    if message.stop_reason == "max_tokens":
        raise ExtractionError("answer was cut off (max_tokens)")
    text = next((b.text for b in message.content if b.type == "text"), None)
    if text is None:
        raise ExtractionError("no text in answer")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ExtractionError(f"bad JSON: {e}") from e
    good = []
    for r in data.get("recipes", []):
        if r.get("title") and (r.get("ingredients") or r.get("steps")):
            r["allergen_flags"] = [f for f in r.get("allergen_flags", []) if f in FLAGS]
            good.append(r)
    data["recipes"] = good
    return data
