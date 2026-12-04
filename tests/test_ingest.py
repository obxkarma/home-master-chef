import json
from types import SimpleNamespace as NS

import pymupdf as fitz

from hmc import config, db, ingest


def test_render_splits_spreads_and_collects(tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    lib.mkdir()
    doc = fitz.open()
    doc.new_page(width=500, height=700).insert_text((50, 50), "single page")
    doc.new_page(width=1000, height=700).insert_text((50, 50), "spread")
    doc.save(lib / "My Book 1-393.pdf")
    monkeypatch.setattr(config, "LIBRARY_DIR", lib)
    monkeypatch.setattr(config, "PAGES_DIR", tmp_path / "pages")
    conn = db.connect(tmp_path / "t.sqlite3")
    ingest.cmd_scan(conn, NS())
    ingest.cmd_render(conn, NS(force=False))
    pages = conn.execute("SELECT * FROM pages ORDER BY seq").fetchall()
    assert [(p["pdf_page"], p["half"]) for p in pages] == [(1, ""), (2, "L"), (2, "R")]
    assert conn.execute("SELECT title FROM books").fetchone()[0] == "My Book"

    params = ingest._params_for(conn, pages[0])
    assert len([b for b in params["messages"][0]["content"] if b["type"] == "image"]) == 2

    answer = {"printed_page": "12", "recipes": [{
        "title": "Poulet Rôti", "original_title": "", "cuisine": "French", "course": "main",
        "occasions": ["weeknight"], "servings": "4", "total_time": "", "ingredients": ["1 chicken", "2 tbsp butter"],
        "steps": ["Roast at 425°F."], "notes": "", "protein": "chicken", "vegetarian": False,
        "allergen_flags": [], "keywords": ["roast"]}]}
    msg = NS(stop_reason="end_turn", content=[NS(type="text", text=json.dumps(answer))])
    from hmc.extract import parse_message
    assert ingest.store_result(conn, pages[0], parse_message(msg)) == 1
    conn.commit()
    hits = db.search(conn, "roast chicken", "both")
    assert hits[0]["title"] == "Poulet Rôti" and hits[0]["printed_page"] == "12"
