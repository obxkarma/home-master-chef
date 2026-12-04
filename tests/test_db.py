from hmc import db


def setup(tmp_path):
    conn = db.connect(tmp_path / "t.sqlite3")
    conn.execute("INSERT INTO books(id, title, pdf_path, pdf_pages) VALUES (1, 'Test Book', 'x.pdf', 2)")
    conn.execute("INSERT INTO pages(id, book_id, seq, pdf_page, image_path) VALUES (1, 1, 1, 1, 'p.jpg')")
    base = dict(cuisine="French", course="main", occasions=["entertaining"], servings="4", total_time="",
                steps=["Cook."], notes="", vegetarian=False, allergen_flags=[], keywords=["roast"])
    ids = {}
    ids["chicken"] = db.add_recipe(conn, 1, 1, dict(base, title="Roast Chicken with Gravy", protein="chicken",
                                                   ingredients=["1 chicken", "2 tbsp vegetable oil"]))
    ids["shrimp"] = db.add_recipe(conn, 1, 1, dict(base, title="Shrimp Scampi", protein="shellfish",
                                                  ingredients=["1 lb shrimp", "garlic"]))
    ids["pork"] = db.add_recipe(conn, 1, 1, dict(base, title="Roast Pork", protein="red_meat",
                                                ingredients=["1 pork loin"]))
    conn.commit()
    return conn, ids


def test_search_filters_by_audience(tmp_path):
    conn, ids = setup(tmp_path)
    both = {r["title"] for r in db.search(conn, "roast shrimp scampi chicken pork", "both")}
    cliff = {r["title"] for r in db.search(conn, "roast shrimp scampi chicken pork", "cliff")}
    assert both == {"Roast Chicken with Gravy"}
    assert cliff == {"Roast Chicken with Gravy", "Shrimp Scampi"}


def test_get_recipe_refuses_blocked(tmp_path):
    conn, ids = setup(tmp_path)
    assert db.get_recipe(conn, ids["shrimp"], "both") is None
    assert db.get_recipe(conn, ids["shrimp"], "cliff") is not None
    assert db.get_recipe(conn, ids["pork"], "cliff") is None
    r = db.get_recipe(conn, ids["chicken"], "both")
    assert r["screen"]["status"] == "swap"
    assert r["screen"]["swaps"][0]["found"] == "vegetable oil"


def test_rescreen(tmp_path):
    conn, _ = setup(tmp_path)
    counts = db.rescreen_all(conn)
    assert counts["both:blocked"] == 2
    assert counts["cliff:blocked"] == 1
