"""Build the recipe database from the cookbook PDFs.

Run these in order (from the repo folder):

    python -m hmc.ingest scan            # find the PDFs
    python -m hmc.ingest render          # turn every page into a JPEG (local, free, takes a while)
    python -m hmc.ingest sample --pages 6   # try a few pages right away and see the cost per page
    python -m hmc.ingest submit          # send all remaining pages as Message Batches (half price)
    python -m hmc.ingest collect         # fetch finished batches; re-run until nothing is pending
    python -m hmc.ingest stats

After editing hmc/rules.py:  python -m hmc.ingest rescreen
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import config, db
from .extract import ExtractionError, build_params, parse_message

# Claude Opus 5.5 list prices per million tokens; batches are half price.
PRICE_IN, PRICE_OUT = 4.00, 20.00


def _client():
    import anthropic
    return anthropic.Anthropic()


def book_title(pdf: Path) -> str:
    name = re.sub(r"\s+\d+\s*-\s*(?:\d+|END)$", "", pdf.stem, flags=re.IGNORECASE)
    return name.strip()


def cmd_scan(conn, args) -> None:
    import pymupdf as fitz
    pdfs = sorted(config.LIBRARY_DIR.rglob("*.pdf"))
    if not pdfs:
        sys.exit(f"No PDFs found under {config.LIBRARY_DIR}")
    for pdf in pdfs:
        with fitz.open(pdf) as doc:
            n = doc.page_count
        conn.execute("INSERT OR IGNORE INTO books(title, pdf_path, pdf_pages) VALUES (?, ?, ?)",
                     (book_title(pdf), str(pdf), n))
        print(f"{n:5d} pages  {pdf.relative_to(config.LIBRARY_DIR)}")
    conn.commit()


def cmd_render(conn, args) -> None:
    import pymupdf as fitz
    for book in conn.execute("SELECT * FROM books ORDER BY id").fetchall():
        if conn.execute("SELECT COUNT(*) FROM pages WHERE book_id=?", (book["id"],)).fetchone()[0] and not args.force:
            print(f"already rendered: {book['title']} ({Path(book['pdf_path']).name})")
            continue
        conn.execute("DELETE FROM pages WHERE book_id=? AND status='new'", (book["id"],))
        out_dir = config.PAGES_DIR / f"book{book['id']:03d}"
        out_dir.mkdir(parents=True, exist_ok=True)
        seq = 0
        with fitz.open(book["pdf_path"]) as doc:
            for i, page in enumerate(doc, start=1):
                rect = page.rect
                halves = [("", rect)]
                if rect.width / rect.height > config.SPREAD_RATIO:
                    mid = rect.x0 + rect.width / 2
                    halves = [("L", fitz.Rect(rect.x0, rect.y0, mid, rect.y1)),
                              ("R", fitz.Rect(mid, rect.y0, rect.x1, rect.y1))]
                for half, clip in halves:
                    zoom = config.RENDER_LONG_SIDE / max(clip.width, clip.height)
                    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, colorspace=fitz.csGRAY)
                    seq += 1
                    path = out_dir / f"{seq:05d}.jpg"
                    pix.save(str(path), jpg_quality=config.JPEG_QUALITY)
                    conn.execute("INSERT OR REPLACE INTO pages(book_id, seq, pdf_page, half, image_path)"
                                 " VALUES (?, ?, ?, ?, ?)", (book["id"], seq, i, half, str(path)))
                if i % 25 == 0:
                    print(f"  {book['title']}: {i}/{book['pdf_pages']}", flush=True)
                    conn.commit()
        conn.commit()
        print(f"rendered {seq} page images: {book['title']} ({Path(book['pdf_path']).name})")


def _next_page(conn, page):
    return conn.execute("SELECT * FROM pages WHERE book_id=? AND seq=?", (page["book_id"], page["seq"] + 1)).fetchone()


def _params_for(conn, page) -> dict:
    nxt = _next_page(conn, page)
    title = conn.execute("SELECT title FROM books WHERE id=?", (page["book_id"],)).fetchone()[0]
    return build_params(Path(page["image_path"]), Path(nxt["image_path"]) if nxt else None, title)


def store_result(conn, page, data: dict) -> int:
    conn.execute("DELETE FROM recipes_fts WHERE rowid IN (SELECT id FROM recipes WHERE page_id=?)", (page["id"],))
    conn.execute("DELETE FROM screens WHERE recipe_id IN (SELECT id FROM recipes WHERE page_id=?)", (page["id"],))
    conn.execute("DELETE FROM recipes WHERE page_id=?", (page["id"],))
    printed = data.get("printed_page") or None
    for rec in data["recipes"]:
        rec.setdefault("printed_page", printed)
        rec["printed_page"] = rec.get("printed_page") or printed
        db.add_recipe(conn, page["id"], page["book_id"], rec)
    conn.execute("UPDATE pages SET status='done', printed_page=?, error=NULL WHERE id=?", (printed, page["id"]))
    return len(data["recipes"])


def cmd_sample(conn, args) -> None:
    """Extract a handful of pages right away (full price) to check quality and cost."""
    client = _client()
    pages = conn.execute("SELECT * FROM pages WHERE status='new' ORDER BY RANDOM() LIMIT ?", (args.pages,)).fetchall()
    tin = tout = 0
    for p in pages:
        msg = client.messages.create(**_params_for(conn, p))
        tin += msg.usage.input_tokens
        tout += msg.usage.output_tokens
        try:
            n = store_result(conn, p, parse_message(msg))
            print(f"book {p['book_id']} page {p['seq']}: {n} recipe(s)")
        except ExtractionError as e:
            print(f"book {p['book_id']} page {p['seq']}: {e}")
        conn.commit()
    if pages:
        per_page = (tin * PRICE_IN + tout * PRICE_OUT) / 1e6 / len(pages)
        remaining = conn.execute("SELECT COUNT(*) FROM pages WHERE status='new'").fetchone()[0]
        print(f"\nAverage per page: {tin // len(pages)} input + {tout // len(pages)} output tokens = ${per_page:.3f}")
        print(f"Estimated cost for the remaining {remaining} pages with batches (half price): "
              f"${per_page * remaining / 2:,.2f}")


def cmd_submit(conn, args) -> None:
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    client = _client()
    sql = "SELECT * FROM pages WHERE status='new' ORDER BY book_id, seq"
    pages = conn.execute(sql + (f" LIMIT {int(args.limit)}" if args.limit else "")).fetchall()
    if not pages:
        print("Nothing to submit.")
        return
    for start in range(0, len(pages), config.BATCH_CHUNK):
        chunk = pages[start:start + config.BATCH_CHUNK]
        reqs = [Request(custom_id=f"p{p['id']}", params=MessageCreateParamsNonStreaming(**_params_for(conn, p)))
                for p in chunk]
        batch = client.messages.batches.create(requests=reqs)
        conn.execute("INSERT INTO batches(id, request_count) VALUES (?, ?)", (batch.id, len(reqs)))
        conn.executemany("UPDATE pages SET status='submitted', batch_id=? WHERE id=?",
                         [(batch.id, p["id"]) for p in chunk])
        conn.commit()
        print(f"submitted batch {batch.id} with {len(reqs)} pages")
    print("Batches usually finish within an hour. Then run: python -m hmc.ingest collect")


def cmd_collect(conn, args) -> None:
    client = _client()
    pending = conn.execute("SELECT id FROM batches WHERE status='submitted'").fetchall()
    if not pending:
        print("No batches pending.")
    for (bid,) in pending:
        batch = client.messages.batches.retrieve(bid)
        if batch.processing_status != "ended":
            c = batch.request_counts
            print(f"{bid}: still running ({c.succeeded} done, {c.processing} processing)")
            continue
        found = errors = 0
        for res in client.messages.batches.results(bid):
            page = conn.execute("SELECT * FROM pages WHERE id=?", (int(res.custom_id[1:]),)).fetchone()
            if page is None:
                continue
            if res.result.type == "succeeded":
                try:
                    found += store_result(conn, page, parse_message(res.result.message))
                    continue
                except ExtractionError as e:
                    err = str(e)
            else:
                err = res.result.type
            errors += 1
            # Put the page back in the queue once so the next `submit` retries it; a second failure sticks.
            give_up = args.no_retry or page["error"] is not None
            conn.execute("UPDATE pages SET status=?, error=? WHERE id=?",
                         ("error" if give_up else "new", err, page["id"]))
        conn.execute("UPDATE batches SET status='collected' WHERE id=?", (bid,))
        conn.commit()
        print(f"{bid}: {found} recipes stored, {errors} pages to retry")
    print(db.stats(conn))


def cmd_rescreen(conn, args) -> None:
    print(db.rescreen_all(conn))


def cmd_stats(conn, args) -> None:
    for k, v in db.stats(conn).items():
        print(f"{k:>20}: {v}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m hmc.ingest", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan")
    r = sub.add_parser("render")
    r.add_argument("--force", action="store_true", help="re-render books already rendered")
    s = sub.add_parser("sample")
    s.add_argument("--pages", type=int, default=6)
    sb = sub.add_parser("submit")
    sb.add_argument("--limit", type=int, default=0, help="only submit this many pages")
    c = sub.add_parser("collect")
    c.add_argument("--no-retry", action="store_true", help="mark failed pages as error instead of re-queueing")
    sub.add_parser("rescreen")
    sub.add_parser("stats")
    args = ap.parse_args(argv)
    conn = db.connect()
    globals()[f"cmd_{args.cmd}"](conn, args)


if __name__ == "__main__":
    main()
