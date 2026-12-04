"""Household dietary rules. These are HARD filters: a blocked recipe is never shown.

Two audiences:
  * "both"  - Tish is eating (the default). Her allergies apply.
  * "cliff" - Cliff is cooking just for himself. Allergies are lifted, shellfish is allowed.

Rules that apply to everyone, always: no beef, lamb, pork or other red meat; only avocado
and olive oil (sesame oil in moderation); grass-fed butter and ghee; organic whole foods;
wild-caught fish; free-range, organically fed, antibiotic- and hormone-free, air-chilled chicken.

How a recipe is screened:
  1. Mandatory swaps are found first (e.g. "vegetable oil" -> avocado or olive oil). The
     swapped text is removed before step 2, so "sunflower oil" is a swap, not a block.
  2. Blocking terms are searched in the title, ingredients and steps.
  3. Allergen flags that Claude raised while reading the page are added on top. A flag that
     the word lists did not find still blocks the recipe (union, never intersection).
  4. Caution terms (ingredients that often hide an allergen, like mayonnaise) do not block,
     but the assistant must tell the cook to check the label.

Edit the lists below to change the rules, then run `python -m hmc.ingest rescreen`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

AUDIENCES = ("both", "cliff")

# ---------------------------------------------------------------------------
# Mandatory swaps (apply to every audience). Pattern -> replacement.
# Ordered most specific first; each piece of text is only swapped once.
# ---------------------------------------------------------------------------
SWAPS: list[tuple[str, str, str]] = [
    # (label, regex, replacement)
    ("sunflower oil", r"sunflower(?:[- ]seed)? oil", "avocado oil (Tish is allergic to sunflower)"),
    ("safflower oil", r"safflower oil", "avocado oil (Tish is allergic to safflower)"),
    ("soybean oil", r"soy(?:a|bean)? oil", "avocado oil (Tish is allergic to soy)"),
    ("seed oil", r"(?:vegetable|salad|cooking|corn|canola|rapeseed|cottonseed|peanut|groundnut|"
                 r"grapeseed|rice bran|palm|mazola|wesson|crisco) oils?", "avocado oil or olive oil"),
    ("seed oil", r"\bvegetable shortening\b|\bshortening\b|\bcrisco\b", "grass-fed butter (or avocado oil for frying)"),
    ("margarine", r"\bmargarine\b|\boleo(?:margarine)?\b", "grass-fed butter (Irish or New Zealand)"),
    ("lard", r"\blard\b|\bleaf lard\b", "grass-fed butter or ghee"),
    ("oil (unspecified)", r"(?<!olive[ -])(?<!avocado[ -])(?<!sesame[ -])\b(?:hot |deep[- ]fat |frying )?oil\b(?! of)",
     "avocado oil (or olive oil)"),
    ("red-meat stock", r"\b(?:beef|veal|brown|oxtail) (?:stock|broth|bouillon|consomm[eé]|cubes?|base)\b",
     "chicken stock (organic, air-chilled)"),
    ("meat drippings", r"\b(?:beef|pork|bacon|ham|sausage) (?:drippings|fat|grease)\b",
     "grass-fed butter or schmaltz from organic chicken"),
]

# ---------------------------------------------------------------------------
# Blocking terms. Each entry: (reason, regex). Matched case-insensitively on word boundaries.
# ---------------------------------------------------------------------------
_PLURAL = r"(?:e?s)?"

def _words(*words: str) -> str:
    return r"\b(?:" + "|".join(words) + r")" + _PLURAL + r"\b"

BLOCK_ALWAYS: list[tuple[str, str]] = [
    ("beef/veal", _words("beef", "veal", "beefsteak", "brisket", "sirloin", "tenderloin of beef", "filet mignon",
                         "chuck", "corned beef", "pastrami", "oxtail", "short rib", "hamburger", "ground round",
                         "suet", "bone marrow", "marrow bone", "tripe", "sweetbread", "tongue", "boeuf", "veau",
                         "bresaola", "osso buco", "bolognese")),
    ("pork", _words("pork", "ham", "bacon", "pancetta", "prosciutto", "guanciale", "salami", "pepperoni",
                    "chorizo", "sausage", "hot dog", "frankfurter", "wiener", "bratwurst", "kielbasa",
                    "mortadella", "speck", "lardon", "lardoon", "salt pork", "fatback", "chitterling",
                    "spare ?rib", "pork rind", "crackling", "jambon", "porc", "coppa", "capicola", "nduja",
                    "boudin", "andouille", "head cheese", "scrapple", "trotter", "pig")),
    ("lamb/mutton/goat", _words("lamb", "mutton", "goat", "agneau", "gigot")),
    ("other red meat", _words("venison", "rabbit", "hare", "bison", "buffalo", "elk", "boar", "liver sausage")),
]

BLOCK_TISH: list[tuple[str, str]] = [
    ("soy", _words("soy", "soya", "soybean", "soy sauce", "shoyu", "tamari", "tofu", "tempeh", "miso",
                   "edamame", "natto", "yuba", "teriyaki", "hoisin", "kecap manis", "lecithin", "tvp",
                   "textured vegetable protein", "bean curd", "ponzu", "doenjang", "gochujang")),
    ("shellfish", _words("shellfish", "shrimp", "prawn", "crab", "crabmeat", "lobster", "langoustine", "crawfish",
                         "crayfish", "scampi", "clam", "oyster", "mussel", "scallop", "cockle", "whelk", "periwinkle",
                         "abalone", "conch", "squid", "calamari", "octopus", "cuttlefish", "sea urchin", "uni",
                         "shrimp paste", "belacan", "kapi", "oyster sauce", "coquille", "moules",
                         "crevette", "homard", "seafood", "fruits de mer", "dried shrimp", "bagoong", "chowder of clam")),
    ("sunflower", _words("sunflower", "sunflower seed", "sunflower lecithin", "sunbutter")),
    ("safflower", _words("safflower")),
    ("eggplant", _words("eggplant", "aubergine", "brinjal", "baingan", "baigan", "ringan", "ringna", "ravaiya",
                        "melanzane", "melanzana", "parmigiana di melanzane", "ratatouille", "moussaka",
                        "baba ghanoush", "baba ganoush", "caponata", "imam bayildi")),
    ("cucumber", _words("cucumber", "gherkin", "cornichon", "dill pickle", "bread and butter pickle", "sweet pickle", "pickle relish",
                        "pickle spear", "pickle chip",
                        "kakdi", "kakri", "tzatziki", "raita", "sunomono", "kyuri", "concombre", "cetriolo")),
    ("almond", _words("almond", "marzipan", "frangipane", "amaretto", "amaretti", "orgeat", "badam", "amandine",
                      "amande", "mandorla", "macaron", "mixed nuts", "nut flour",
                      "frangipani", "almond paste", "blanched almond")),
]

# ---------------------------------------------------------------------------
# Caution terms: allowed, but the assistant must tell the cook to check the label / source.
# ---------------------------------------------------------------------------
CAUTION_TISH: list[tuple[str, str]] = [
    ("mayonnaise is usually made with soybean oil; use avocado-oil mayo or make it with olive oil",
     _words("mayonnaise", "mayo", "aioli", "remoulade", "tartar sauce", "thousand island")),
    ("Worcestershire sauce can contain soy; check the label (Lea & Perrins US is soy-free)",
     _words("worcestershire")),
    ("fish sauce is normally anchovy-only but some brands add shrimp or soy; check the label",
     _words("fish sauce", "nam pla", "nuoc mam")),
    ("curry pastes often contain shrimp paste; check the label or make it from scratch",
     _words("curry paste", "red curry paste", "green curry paste", "massaman paste")),
    ("bouillon cubes and stock bases often contain soy or seed oils; use real organic chicken stock",
     _words("bouillon cube", "stock cube", "bouillon", "stock base")),
    ("store-bought bread, crackers and baked goods often contain soy lecithin or seed oils; check the label",
     _words("cracker", "bread crumb", "breadcrumb", "cake mix", "pastry shell", "pie shell", "puff pastry")),
    ("pesto and nut mixes sometimes contain almonds; check or make it yourself with pine nuts",
     _words("pesto", "romesco", "dukkah", "granola")),
    ("chocolate often contains soy lecithin; choose a soy-free brand", _words("chocolate", "cocoa")),
]
CAUTION_ALWAYS: list[tuple[str, str]] = [
    ("gelatin is usually made from pork or beef; use a fish gelatin or agar-agar", _words("gelatin", "gelatine", "aspic")),
]

# Allergen/meat flags Claude may raise during extraction, and what each means.
FLAG_RULES: dict[str, tuple[str, str]] = {
    # flag: (reason, audience scope: "always" or "tish")
    "beef": ("beef/veal", "always"),
    "pork": ("pork", "always"),
    "lamb": ("lamb/mutton/goat", "always"),
    "other_red_meat": ("other red meat", "always"),
    "soy": ("soy", "tish"),
    "shellfish": ("shellfish", "tish"),
    "sunflower": ("sunflower", "tish"),
    "safflower": ("safflower", "tish"),
    "eggplant": ("eggplant", "tish"),
    "cucumber": ("cucumber", "tish"),
    "almond": ("almond", "tish"),
}

SOURCING_NOTES = [
    "Chicken: free-range, organically fed, no antibiotics or hormones, air chilled.",
    "Fish: wild-caught only.",
    "Butter and ghee: grass-fed, preferably Irish or New Zealand (A2 cows).",
    "Oils: avocado or olive oil only; sesame oil in moderation is fine.",
    "Produce and pantry: organic, whole foods where possible.",
]


@dataclass
class Screen:
    status: str  # "safe", "swap" (safe once the swaps are made) or "blocked"
    blocked: list[str] = field(default_factory=list)  # human-readable reasons
    swaps: list[dict] = field(default_factory=list)  # {"label", "found", "use"}
    cautions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"status": self.status, "blocked": self.blocked, "swaps": self.swaps, "cautions": self.cautions}


_FLAGS = re.IGNORECASE


def _find_swaps(text: str) -> tuple[list[dict], str]:
    """Return the mandatory swaps in `text` and the text with those spans blanked out."""
    found: list[dict] = []
    for label, pattern, use in SWAPS:
        def _sub(m: re.Match) -> str:
            found.append({"label": label, "found": m.group(0), "use": use})
            return " " * len(m.group(0))
        text = re.sub(pattern, _sub, text, flags=_FLAGS)
    return found, text


def _scan(text: str, rules: list[tuple[str, str]]) -> list[str]:
    hits = []
    for reason, pattern in rules:
        m = re.search(pattern, text, flags=_FLAGS)
        if m:
            hits.append(f"{reason} ('{m.group(0).strip()}')")
    return hits


def screen_text(text: str, audience: str, claude_flags: list[str] | None = None) -> Screen:
    if audience not in AUDIENCES:
        raise ValueError(f"unknown audience {audience!r}")
    swaps, remaining = _find_swaps(text)
    blocked = _scan(remaining, BLOCK_ALWAYS)
    cautions = [r.split(" ('")[0] for r in _scan(remaining, CAUTION_ALWAYS)]
    if audience == "both":
        blocked += _scan(remaining, BLOCK_TISH)
        cautions += [r.split(" ('")[0] for r in _scan(remaining, CAUTION_TISH)]
    found_reasons = {b.split(" ('")[0] for b in blocked}
    for flag in claude_flags or []:
        rule = FLAG_RULES.get(flag)
        if not rule:
            continue
        reason, scope = rule
        if scope == "tish" and audience != "both":
            continue
        if reason not in found_reasons:
            blocked.append(f"{reason} (flagged when the page was read)")
            found_reasons.add(reason)
    # De-duplicate swaps by (label, found text), keeping order.
    seen, uniq = set(), []
    for s in swaps:
        key = (s["label"], s["found"].lower())
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    status = "blocked" if blocked else ("swap" if uniq else "safe")
    return Screen(status=status, blocked=blocked, swaps=uniq, cautions=list(dict.fromkeys(cautions)))


def screen_recipe(recipe: dict, audience: str) -> Screen:
    """Screen a recipe dict with keys title, ingredients (list[str]), steps (list[str]), allergen_flags."""
    parts = [recipe.get("title", ""), *recipe.get("ingredients", []), *recipe.get("steps", []),
             recipe.get("notes", "") or ""]
    return screen_text("\n".join(parts), audience, recipe.get("allergen_flags") or [])


def check_reply(text: str, audience: str) -> list[str]:
    """Final safety net on the assistant's own reply: blocked terms that appear in it.

    Lines that only warn about an ingredient ("no soy sauce", "avoid shrimp") are skipped.
    """
    warn = re.compile(r"\b(?:no|not|never|avoid|without|free|instead of|replace[sd]?|swap(?:ped)?|"
                      r"substitut\w*|skip|omit\w*|allerg\w*|excluded?|blocked)\b", _FLAGS)
    hits: list[str] = []
    for line in text.splitlines():
        if warn.search(line):
            continue
        s = screen_text(line, audience)
        hits += s.blocked
        hits += [f"{w['found']} (must be swapped for {w['use']})" for w in s.swaps
                 if w["label"] != "oil (unspecified)"]
    return list(dict.fromkeys(hits))


def rules_summary(audience: str) -> str:
    """Plain-language rules for the system prompt."""
    lines = [
        "HOUSEHOLD RULES (hard rules, never relax them):",
        "- Nobody eats beef, veal, lamb, mutton, goat, pork (including ham, bacon, lard, pancetta,"
        " prosciutto, sausage) or other red meat. Proteins are poultry and fish only.",
        "- Only avocado oil and olive oil. Sesame oil in moderation is fine. Every other oil or"
        " shortening (vegetable, canola, corn, peanut, soybean, sunflower, safflower, margarine,"
        " Crisco) must be swapped.",
        *[f"- {n}" for n in SOURCING_NOTES],
    ]
    if audience == "both":
        lines += [
            "- Tish is eating. She is ALLERGIC to: soy (soy sauce, tamari, tofu, miso, edamame, lecithin,"
            " hoisin, teriyaki), shellfish (shrimp, crab, lobster, clams, oysters, mussels, scallops,"
            " squid, octopus, shrimp paste, oyster sauce), sunflower and safflower (seeds and oils),"
            " eggplant, cucumber (including pickles, raita, tzatziki), and almonds (marzipan,"
            " frangipane, amaretto, almond flour or milk). Never include these, not even as a garnish"
            " or an optional ingredient.",
            "- Tish is Gujarati and mostly vegetarian, but enjoys fish and chicken gravies.",
        ]
    else:
        lines += ["- Cliff is cooking just for himself: no allergies apply, and shellfish is allowed."]
    return "\n".join(lines)
