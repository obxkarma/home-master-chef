"""The chat brain: Claude with two tools over the local recipe database.

Safety layers, in order:
  1. Blocked recipes never leave the database: search and get_recipe filter them out.
  2. The system prompt states every household rule as a hard rule.
  3. Every reply is scanned for blocked ingredients before it is shown. If one slips
     through, Claude is asked once to rewrite; if it is still there, the reply is withheld.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import anthropic

from . import config, db
from .rules import check_reply, rules_summary

TOOLS = [
    {
        "name": "search_recipes",
        "description": (
            "Search the household cookbook library. Only recipes that are safe for the people eating are ever "
            "returned. Search with a few plain words (ingredients, dish names, techniques, occasions); call it "
            "several times with different words to cover an idea, e.g. 'roast chicken', 'coq au vin', 'gravy'."),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Plain search words."},
                "cuisine": {"type": "string", "description": "Optional cuisine filter, e.g. French, Italian, Indian."},
                "course": {"type": "string", "description": "Optional course filter, e.g. main, soup, dessert."},
                "vegetarian_only": {"type": "boolean", "description": "Only vegetarian recipes."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_recipe",
        "description": "Get the full recipe (ingredients, method, required swaps, label cautions) by its id.",
        "input_schema": {
            "type": "object",
            "properties": {"recipe_id": {"type": "integer"}},
            "required": ["recipe_id"],
            "additionalProperties": False,
        },
    },
]

BASE_SYSTEM = """You are Home Master Chef, a warm, expert cooking assistant for Cliff and Tish's household.
You draw on their own digitized cookbook library: Mastering the Art of French Cooking, Joy of Cooking,
America Cooks, Cooking with Herbs and Spices, The OLIO Cookery Book, and any others they add.

What you do:
- Suggest recipes for any occasion from the library first (use search_recipes, several searches if needed),
  giving each suggestion's title, book and printed page. Offer 2 to 4 good options with a line on why each fits.
- When they pick one, call get_recipe and walk them through it: a shopping list adapted to the household
  rules, then clear numbered steps with times and temperatures, and timing tips. Offer to go one step at a time.
- Apply every required swap that get_recipe lists, and say what you swapped. Pass on every label caution.
- Cliff's favourite cuisines are Italian and French, then Thai, Indian and Japanese. Tish is Gujarati.
- If nothing in the library fits, you may suggest a recipe from your own knowledge, clearly labelled as
  not from their books, and it must follow every rule below.
- Old cookbooks use dated methods. Point out food-safety updates (e.g. poultry to 165°F / 74°C) when relevant.

{rules}

If a request conflicts with these rules, say so kindly and offer the closest safe alternative."""


def system_prompt(audience: str) -> str:
    return BASE_SYSTEM.format(rules=rules_summary(audience))


def _compact(rec: dict) -> dict:
    return {"id": rec["id"], "title": rec["title"], "book": rec["book"], "page": rec.get("printed_page"),
            "cuisine": rec.get("cuisine"), "course": rec.get("course"), "occasions": rec.get("occasions"),
            "needs_swaps": [s["found"] for s in rec["screen"]["swaps"]]}


def run_tool(conn, name: str, args: dict, audience: str) -> tuple[str, bool]:
    if name == "search_recipes":
        hits = db.search(conn, args.get("query", ""), audience, args.get("cuisine"), args.get("course"),
                         bool(args.get("vegetarian_only")))
        return json.dumps({"results": [_compact(h) for h in hits]}), False
    if name == "get_recipe":
        rec = db.get_recipe(conn, int(args["recipe_id"]), audience)
        if rec is None:
            return "That recipe is not available: it does not exist or it breaks a household rule.", True
        out = {k: rec.get(k) for k in ("id", "title", "original_title", "book", "printed_page", "cuisine", "course",
                                        "servings", "total_time", "ingredients", "steps", "notes")}
        out["required_swaps"] = rec["screen"]["swaps"]
        out["label_cautions"] = rec["screen"]["cautions"]
        return json.dumps(out, ensure_ascii=False), False
    return f"Unknown tool {name}", True


@dataclass
class Chat:
    audience: str = "both"
    messages: list = field(default_factory=list)  # full API history, content blocks kept as returned
    transcript: list = field(default_factory=list)  # (role, text) pairs for display

    def _create(self, client, messages):
        return client.beta.messages.create(
            model=config.CHAT_MODEL,
            max_tokens=16000,
            system=system_prompt(self.audience),
            tools=TOOLS,
            messages=messages,
            output_config={"effort": "medium"},
            cache_control={"type": "ephemeral"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def _loop(self, client, conn, messages) -> str:
        for _ in range(12):  # tool rounds per reply
            resp = self._create(client, messages)
            if resp.stop_reason == "refusal":
                messages.append({"role": "assistant", "content": resp.content})
                return "Sorry, I can't help with that one."
            messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason == "pause_turn":
                continue
            calls = [b for b in resp.content if b.type == "tool_use"]
            if not calls:
                return "".join(b.text for b in resp.content if b.type == "text")
            results = []
            for call in calls:
                text, is_err = run_tool(conn, call.name, call.input, self.audience)
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": text, "is_error": is_err})
            messages.append({"role": "user", "content": results})
        return "Sorry, that took too many steps. Could you ask in a simpler way?"

    def send(self, client: anthropic.Anthropic, conn, user_text: str) -> str:
        self.messages.append({"role": "user", "content": user_text})
        reply = self._loop(client, conn, self.messages)
        hits = check_reply(reply, self.audience)
        if hits:
            self.messages.append({"role": "user", "content": (
                "[Automatic safety check, not from the cook] Your last reply mentions ingredients that break the household rules: "
                + "; ".join(hits) + ". Rewrite the whole reply without them (use safe substitutes), and do "
                "not mention this check.")})
            reply = self._loop(client, conn, self.messages)
            hits = check_reply(reply, self.audience)
            if hits:
                reply = ("I held back my answer because it still mentioned something on the household's "
                         "do-not-use list (" + "; ".join(hits) + "). Please ask again or choose another dish.")
        self.transcript += [("user", user_text), ("assistant", reply)]
        return reply
