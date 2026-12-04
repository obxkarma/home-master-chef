import pytest

from hmc.rules import check_reply, screen_recipe, screen_text


def rec(*ingredients, title="Test", steps=(), flags=()):
    return {"title": title, "ingredients": list(ingredients), "steps": list(steps), "allergen_flags": list(flags)}


@pytest.mark.parametrize("item", [
    "2 tbsp soy sauce", "1 block tofu", "1 tbsp white miso", "½ cup shelled edamame", "tamari to taste",
    "1 lb shrimp", "2 lobster tails", "1 dozen oysters", "3 tbsp oyster sauce", "1 tsp shrimp paste",
    "½ cup squid rings", "1 cup sunflower seeds", "1 medium eggplant", "2 baby aubergines",
    "1 English cucumber", "¼ cup chopped dill pickles", "1 cup raita", "½ cup sliced almonds",
    "4 oz marzipan", "2 tbsp amaretto", "1 cup almond flour", "1 lb ringan (Gujarati eggplant)",
])
def test_tish_allergens_block_for_both_but_not_cliff(item):
    assert screen_recipe(rec(item), "both").status == "blocked"
    assert screen_recipe(rec(item), "cliff").status != "blocked"


@pytest.mark.parametrize("item", [
    "2 lb beef chuck", "1 veal shank", "4 slices bacon", "¼ lb pancetta", "1 ham hock", "1 lb Italian sausage",
    "1 leg of lamb", "6 oz prosciutto", "1 lb ground pork", "1 lb mutton", "4 venison steaks",
])
def test_red_meat_blocked_for_everyone(item):
    for aud in ("both", "cliff"):
        assert screen_recipe(rec(item), aud).status == "blocked", (item, aud)


@pytest.mark.parametrize("item,label", [
    ("3 tbsp vegetable oil", "seed oil"), ("1 cup salad oil", "seed oil"), ("½ cup canola oil", "seed oil"),
    ("1 cup Crisco", "seed oil"), ("4 tbsp margarine", "margarine"), ("½ cup lard", "lard"),
    ("2 tbsp sunflower oil", "sunflower oil"), ("2 tbsp safflower oil", "safflower oil"),
    ("2 cups beef stock", "red-meat stock"), ("oil for frying", "oil (unspecified)"),
])
def test_mandatory_swaps(item, label):
    s = screen_recipe(rec(item), "both")
    assert s.status == "swap", s
    assert s.swaps[0]["label"] == label


@pytest.mark.parametrize("item", [
    "2 tbsp olive oil", "1 tbsp extra-virgin olive oil", "avocado oil", "1 tsp toasted sesame oil",
    "1 free-range chicken", "1 lb wild salmon", "2 tbsp butter", "1 tbsp ghee", "1 cup kidney beans",
    "pan drippings from the roast chicken", "graham crackers", "1 cup mango pickle", "1 tbsp pickled ginger",
    "4 tuna steaks", "1 lb pecans",
])
def test_safe_items_are_not_blocked(item):
    assert screen_recipe(rec(item), "both").status != "blocked", screen_recipe(rec(item), "both")


def test_claude_flag_blocks_even_without_word_match():
    s = screen_recipe(rec("1 cup house sauce", flags=["soy"]), "both")
    assert s.status == "blocked"
    assert "flagged" in s.blocked[0]
    assert screen_recipe(rec("1 cup house sauce", flags=["soy"]), "cliff").status == "safe"
    assert screen_recipe(rec("1 cup stew meat", flags=["beef"]), "cliff").status == "blocked"


def test_allergens_in_steps_and_title_are_caught():
    assert screen_recipe(rec("1 chicken", steps=["Garnish with toasted almonds."]), "both").status == "blocked"
    assert screen_recipe(rec("1 onion", title="Shrimp Creole"), "both").status == "blocked"


def test_cautions():
    s = screen_recipe(rec("1 cup mayonnaise", "1 tbsp Worcestershire sauce"), "both")
    assert s.status == "safe"
    assert len(s.cautions) == 2


def test_check_reply():
    assert check_reply("Toss in 2 tbsp soy sauce at the end.", "both")
    assert not check_reply("Use coconut aminos instead of soy sauce.", "both")
    assert not check_reply("No shrimp here, Tish is allergic.", "both")
    assert check_reply("Add 1 cup vegetable oil.", "both")
    assert not check_reply("Lightly oil the pan with avocado-oil spray.", "both")
    assert not check_reply("Serve with shrimp.", "cliff")
