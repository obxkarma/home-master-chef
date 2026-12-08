"""The one-click 'Add new books' flow must only ever send never-read pages."""
import itertools
import json
import shutil
from types import SimpleNamespace as NS

import pymupdf as fitz
import pytest

from hmc import config, db, ingest

RECIPE = {"title": "Poulet Rôti", "original_title": "", "cuisine": "French", "course": "main",
          "occasions": [], "servings": "", "total_time": "", "ingredients": ["1 chicken"], "steps": ["Roast."],
          "notes": "", "protein": "chicken", "vegetarian": False, "allergen_flags": [], "keywords": []}


class FakeBatches:
    ids = itertools.count(1)  # batch ids stay unique across fakes, like the real API

    def __init__(self, fail_ids=()):
        self.created = []  # list of lists of custom_ids
        self.fail_ids = set(fail_ids)
        self.polls = 0

    def create(self, requests):
        self.created.append([r["custom_id"] for r in requests])
        bid = f"b{next(self.ids)}"
        self.by_id = getattr(self, "by_id", {})
        self.by_id[bid] = self.created[-1]
        return NS(id=bid)

    def retrieve(self, bid):
        self.polls += 1
        ended = self.polls % 2 == 0  # every batch reports "still running" once
        return NS(processing_status="ended" if ended else "in_progress",
                  request_counts=NS(succeeded=0, processing=1))

    def results(self, bid):
        for cid in self.by_id[bid]:
            if cid in self.fail_ids:
                self.fail_ids.discard(cid)  # fails once, succeeds on retry
                yield NS(custom_id=cid, result=NS(type="errored"))
                continue
            msg = NS(stop_reason="end_turn",
                     content=[NS(type="text", text=json.dumps({"printed_page": "", "recipes": [RECIPE]}))])
            yield NS(custom_id=cid, result=NS(type="succeeded", message=msg))


def make_pdf(path, pages=2):
    doc = fitz.open()
    for i in range(pages):
        doc.new_page(width=500, height=700).insert_text((50, 50), f"{path.stem} page {i}")
    doc.save(path)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    d = tmp_path / "lib"
    d.mkdir()
    monkeypatch.setattr(config, "LIBRARY_DIR", d)
    monkeypatch.setattr(config, "PAGES_DIR", tmp_path / "pages")
    monkeypatch.setattr(config, "POLL_SECONDS", 0)
    return d, db.connect(tmp_path / "t.sqlite3")


def run_update(conn, batches):
    client = NS(messages=NS(batches=batches))
    ingest.prepare_update(conn, log=lambda m: None)
    return ingest.finish_update(conn, client, log=lambda m: None, sleep=lambda s: None)


def test_second_update_only_reads_the_new_book(lib):
    d, conn = lib
    make_pdf(d / "Book A.pdf", pages=3)
    first = FakeBatches()
    res = run_update(conn, first)
    assert res.pages_read == 3 and res.recipes_added == 3

    make_pdf(d / "Book B.pdf", pages=2)
    second = FakeBatches()
    new, n, cost = ingest.prepare_update(conn, log=lambda m: None)
    assert new == ["Book B"] and n == 2 and cost == pytest.approx(2 * config.EST_COST_PER_PAGE)
    res = ingest.finish_update(conn, NS(messages=NS(batches=second)), log=lambda m: None, sleep=lambda s: None)
    sent = [cid for b in second.created for cid in b]
    book_b = {f"p{r['id']}" for r in conn.execute("SELECT id FROM pages WHERE book_id=2")}
    assert set(sent) == book_b and res.recipes_added == 2

    third = FakeBatches()
    res = run_update(conn, third)
    assert third.created == [] and res.pages_read == 0


def test_moved_or_renamed_pdf_is_not_new(lib):
    d, conn = lib
    make_pdf(d / "Book A.pdf")
    run_update(conn, FakeBatches())
    (d / "sub").mkdir()
    shutil.move(d / "Book A.pdf", d / "sub" / "Renamed.pdf")
    batches = FakeBatches()
    new, n, _ = ingest.prepare_update(conn, log=lambda m: None)
    assert new == [] and n == 0
    assert conn.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 1
    assert conn.execute("SELECT pdf_path FROM books").fetchone()[0].endswith("Renamed.pdf")


def test_failed_pages_are_retried_once(lib):
    d, conn = lib
    make_pdf(d / "Book A.pdf", pages=3)
    batches = FakeBatches(fail_ids={"p2"})
    res = run_update(conn, batches)
    assert batches.created == [["p1", "p2", "p3"], ["p2"]]
    assert res.recipes_added == 3
    assert conn.execute("SELECT COUNT(*) FROM pages WHERE status='done'").fetchone()[0] == 3


def test_interrupted_render_is_redone_but_read_pages_never_are(lib):
    d, conn = lib
    make_pdf(d / "Book A.pdf", pages=2)
    ingest.scan(conn, log=lambda m: None)
    conn.execute("UPDATE books SET rendered=0")  # simulate a crash mid-render
    assert ingest.render(conn, log=lambda m: None) == 2
    assert ingest.render(conn, log=lambda m: None) == 0


def test_older_database_without_new_columns(lib, tmp_path):
    d, conn = lib
    make_pdf(d / "Book A.pdf")
    run_update(conn, FakeBatches())
    conn.execute("UPDATE books SET rendered=NULL, fingerprint=NULL")  # what an upgraded v1 database looks like
    conn.commit()
    batches = FakeBatches()
    new, n, _ = ingest.prepare_update(conn, log=lambda m: None)
    assert new == [] and n == 0
    assert conn.execute("SELECT fingerprint FROM books").fetchone()[0]


def test_cli_update_asks_before_spending(lib, monkeypatch, capsys):
    d, conn = lib
    make_pdf(d / "Book A.pdf")
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    monkeypatch.setattr(ingest, "_client", lambda: pytest.fail("must not call Claude"))
    ingest.cmd_update(conn, NS(yes=False))
    assert "Nothing was sent" in capsys.readouterr().out
    assert ingest.unread_pages(conn) == 2
