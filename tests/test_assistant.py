from types import SimpleNamespace as NS

from hmc.assistant import Chat
from tests.test_db import setup


class FakeClient:
    """Plays back scripted responses and records each request."""
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        self.requests.append(kw)
        return self.responses.pop(0)


def text(t):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=t)])


def tool(name, inp, id_="t1"):
    return NS(stop_reason="tool_use", content=[NS(type="tool_use", name=name, input=inp, id=id_)])


def test_tool_loop_never_exposes_blocked_recipe(tmp_path):
    conn, ids = setup(tmp_path)
    client = FakeClient([tool("search_recipes", {"query": "shrimp chicken"}),
                         tool("get_recipe", {"recipe_id": ids["shrimp"]}, "t2"),
                         text("How about the Roast Chicken with Gravy from Test Book?")])
    chat = Chat(audience="both")
    reply = chat.send(client, conn, "dinner ideas")
    assert "Roast Chicken" in reply
    search_result = chat.messages[2]["content"][0]["content"]
    assert "Shrimp" not in search_result and "Roast Chicken" in search_result
    blocked = chat.messages[4]["content"][0]
    assert blocked["is_error"] and "not available" in blocked["content"]
    assert "ALLERGIC" in client.requests[0]["system"]


def test_reply_with_allergen_is_rewritten_then_withheld(tmp_path):
    conn, _ = setup(tmp_path)
    client = FakeClient([text("Finish with 2 tbsp soy sauce."), text("Finish with coconut aminos.")])
    assert Chat().send(client, conn, "stir fry?") == "Finish with coconut aminos."
    client = FakeClient([text("Add shrimp."), text("Add more shrimp.")])
    assert "held back" in Chat().send(client, conn, "stir fry?")


def test_cliff_only_has_no_allergy_rules(tmp_path):
    conn, _ = setup(tmp_path)
    client = FakeClient([text("Shrimp scampi it is!")])
    assert Chat(audience="cliff").send(client, conn, "just me tonight") == "Shrimp scampi it is!"
    assert "ALLERGIC" not in client.requests[0]["system"]
