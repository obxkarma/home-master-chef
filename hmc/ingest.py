"""Build and grow the recipe database from the cookbook PDFs.

One step for new books (also the "Add new books" button in the app and Add New Books.bat):

    python -m hmc.ingest update          # finds new PDFs, renders them, shows the cost, asks, reads them

Or the individual steps (from the repo folder):

    python -m hmc.ingest scan            # find the PDFs
    python -m hmc.ingest render          # turn every new book's pages into JPEGs (local, free)
    python -m hmc.ingest sample --pages 6   # try a few pages right away and see the cost per page
    python -m hmc.ingest submit          # send all unread pages as Message Batches (half price)
    python -m hmc.ingest collect         # fetch finished batches; re-run until nothing is pending
    python -m hmc.ingest stats

After editing hmc/rules.py:  python -m hmc.ingest rescreen

Only pages that have never been read are ever sent to Claude. Books already in the database are
recognised by their file contents, so moving or renaming a PDF does not make it count as new.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config, db
from .extract import ExtractionError, build_params, parse_message

# Claude Opus 5.5 list prices per million tokens; batches are half price.
PRICE_IN, PRICE_OUT = 4.00, 20.00

Log = Callable[[str], None]


def _client():
    import anthropic
    return anthropic.Anthropic()


def book_title(pdf: Path) -> str:
    name = re.sub(r"\s+\d+\s*-\s*(?:\d+|END)$", "", pdf.stem, flags=re.IGNORECASE)
    return name.strip()


def fingerprint(pdf: Path, chunk: int = 1 << 20) -> str:
    """Size plus a hash of the first and last MB: fast even for multi-GB scans, and stable across renames."""
    size = pdf.stat().st_size
    h = hashlib.sha256(str(size).encode())
    with open(pdf, "rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(size - chunk, chunk))
            h.update(f.read(chunk))
    return f"{size}:{h.hexdigest()[:32]}"


# ---------------------------------------------------------------------------
# Steps. Each takes a `log` callback so the CLI and the app can both show progress.
# ---------------------------------------------------------------------------

def scan(conn, log: Log = print) -> list[str]:
    """Register PDFs that are not in the database yet. Returns the titles of new books."""
    import pymupdf as fitz
    pdfs = sorted(config.LIBRARY_DIR.rglob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"No PDFs found under {config.LIBRARY_DIR}")
    known_paths = {r["pdf_path"]: r for r in conn.execute("SELECT * FROM books")}
    new = []
    for pdf in pdfs:
        row = known_paths.get(str(pdf))
        if row is not None:
            if not row["fingerprint"]:  # older database: remember this book's fingerprint now
                conn.execute("UPDATE books SET fingerprint=? WHERE id=?", (fingerprint(pdf), row["id"]))
            continue
        fp = fingerprint(pdf)
        moved = conn.execute("SELECT * FROM books WHERE fingerprint=?", (fp,)).fetchone()
        if moved is not None:
            conn.execute("UPDATE books SET pdf_path=? WHERE id=?", (str(pdf), moved["id"]))
            log(f"Already in the library (moved or renamed): {pdf.name}")
            continue
        with fitz.open(pdf) as doc:
            n = doc.page_count
        conn.execute("INSERT INTO books(title, pdf_path, pdf_pages, fingerprint) VALUES (?, ?, ?, ?)",
                     (book_title(pdf), str(pdf), n, fp))
        new.append(book_title(pdf))
        log(f"New book: {pdf.relative_to(config.LIBRARY_DIR)} ({n} pages)")
    conn.commit()
    if not new:
        log("No new books found.")
    return new


def _needs_render(conn, book) -> bool:
    n_pages = conn.execute("SELECT COUNT(*) FROM pages WHERE book_id=?", (book["id"],)).fetchone()[0]
    if book["rendered"] == 1:
        return False
    if book["rendered"] is None:  # older database: rendered if it has pages
        return n_pages == 0
    return True  # rendering started but never finished


def render(conn, log: Log = print, force: bool = False) -> int:
    """Render page images for books that have none yet. Returns the number of images made."""
    import pymupdf as fitz
    made = 0
    for book in conn.execute("SELECT * FROM books ORDER BY id").fetchall():
        if not force and not _needs_render(conn, book):
            continue
        if not Path(book["pdf_path"]).exists():
            log(f"Skipping {book['title']}: file not found at {book['pdf_path']}")
            continue
        read = conn.execute("SELECT COUNT(*) FROM pages WHERE book_id=? AND status!='new'", (book["id"],)).fetchone()[0]
        if read:
            log(f"Skipping {book['title']}: some pages were already sent to Claude.")
            conn.execute("UPDATE books SET rendered=1 WHERE id=?", (book["id"],))
            continue
        conn.execute("DELETE FROM pages WHERE book_id=?", (book["id"],))
        conn.execute("UPDATE books SET rendered=0 WHERE id=?", (book["id"],))
        conn.commit()
        out_dir = config.PAGES_DIR / f"book{book['id']:03d}"
        out_dir.mkdir(parents=True, exist_ok=True)
        seq = 0
        log(f"Rendering {book['title']} ({book['pdf_pages']} pages)...")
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
                    log(f"  {book['title']}: page {i} of {book['pdf_pages']}")
                    conn.commit()
        conn.execute("UPDATE books SET rendered=1 WHERE id=?", (book["id"],))
        conn.commit()
        made += seq
        log(f"Rendered {seq} page images: {book['title']}")
    return made


def unread_pages(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM pages WHERE status='new'").fetchone()[0]


def pending_batches(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM batches WHERE status='submitted'").fetchone()[0]


def estimate(conn) -> float:
    return unread_pages(conn) * config.EST_COST_PER_PAGE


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
        rec["printed_page"] = rec.get("printed_page") or printed
        db.add_recipe(conn, page["id"], page["book_id"], rec)
    conn.execute("UPDATE pages SET status='done', printed_page=?, error=NULL WHERE id=?", (printed, page["id"]))
    return len(data["recipes"])


def submit(conn, client=None, log: Log = print, limit: int = 0) -> int:
    """Send every page that has never been read (status 'new') as batches. Returns pages sent."""
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    sql = "SELECT * FROM pages WHERE status='new' ORDER BY book_id, seq"
    pages = conn.execute(sql + (f" LIMIT {int(limit)}" if limit else "")).fetchall()
    if not pages:
        log("Nothing to submit.")
        return 0
    client = client or _client()
    for start in range(0, len(pages), config.BATCH_CHUNK):
        chunk = pages[start:start + config.BATCH_CHUNK]
        reqs = [Request(custom_id=f"p{p['id']}", params=MessageCreateParamsNonStreaming(**_params_for(conn, p)))
                for p in chunk]
        batch = client.messages.batches.create(requests=reqs)
        # Record the batch at once, so a crash can never cause these pages to be sent (and paid for) twice.
        conn.execute("INSERT INTO batches(id, request_count) VALUES (?, ?)", (batch.id, len(reqs)))
        conn.executemany("UPDATE pages SET status='submitted', batch_id=? WHERE id=?",
                         [(batch.id, p["id"]) for p in chunk])
        conn.commit()
        log(f"Sent {len(reqs)} pages to Claude (batch {batch.id})")
    return len(pages)


def collect(conn, client=None, log: Log = print, no_retry: bool = False) -> dict:
    """Store results from finished batches. Returns counts: recipes, failed, still_running."""
    out = {"recipes": 0, "failed": 0, "still_running": 0}
    pending = conn.execute("SELECT id FROM batches WHERE status='submitted'").fetchall()
    if not pending:
        return out
    client = client or _client()
    for (bid,) in pending:
        batch = client.messages.batches.retrieve(bid)
        if batch.processing_status != "ended":
            c = batch.request_counts
            out["still_running"] += 1
            log(f"Batch {bid}: {c.succeeded} pages done, {c.processing} still being read")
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
            # Put the page back in the queue once so the next submit retries it; a second failure sticks.
            give_up = no_retry or page["error"] is not None
            conn.execute("UPDATE pages SET status=?, error=? WHERE id=?",
                         ("error" if give_up else "new", err, page["id"]))
        conn.execute("UPDATE batches SET status='collected' WHERE id=?", (bid,))
        conn.commit()
        out["recipes"] += found
        out["failed"] += errors
        log(f"Batch {bid} finished: {found} recipes saved" + (f", {errors} pages to retry" if errors else ""))
    return out


def wait_for_batches(conn, client=None, log: Log = print, sleep=time.sleep) -> int:
    """Collect until no batch is running. Returns recipes saved."""
    saved = 0
    while True:
        r = collect(conn, client, log)
        saved += r["recipes"]
        if not pending_batches(conn):
            return saved
        log(f"Checking again in {config.POLL_SECONDS} seconds...")
        sleep(config.POLL_SECONDS)


@dataclass
class UpdateResult:
    new_books: list[str] = field(default_factory=list)
    pages_read: int = 0
    recipes_added: int = 0
    stats: dict = field(default_factory=dict)


def prepare_update(conn, log: Log = print) -> tuple[list[str], int, float]:
    """Free, local part of adding books: find new PDFs and render them. Returns (new books, unread pages, est. $)."""
    new = scan(conn, log)
    render(conn, log)
    n = unread_pages(conn)
    return new, n, n * config.EST_COST_PER_PAGE


def finish_update(conn, client=None, log: Log = print, sleep=time.sleep) -> UpdateResult:
    """Paid part: read every unread page, wait for the results, retry failures once."""
    res = UpdateResult()
    before = db.stats(conn)["recipes"]
    client = client or _client()
    wait_for_batches(conn, client, log, sleep)  # finish anything left from an earlier run first
    for attempt in range(2):  # the second round only re-sends pages that failed in the first
        sent = submit(conn, client, log if attempt == 0 else (lambda m: None))
        if not sent:
            break
        if attempt:
            log(f"Retrying {sent} pages that failed...")
        res.pages_read += sent
        wait_for_batches(conn, client, log, sleep)
    res.stats = db.stats(conn)
    res.recipes_added = res.stats["recipes"] - before
    return res


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def cmd_scan(conn, args) -> None:
    scan(conn)


def cmd_render(conn, args) -> None:
    render(conn, force=args.force)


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
        remaining = unread_pages(conn)
        print(f"\nAverage per page: {tin // len(pages)} input + {tout // len(pages)} output tokens = ${per_page:.3f}")
        print(f"Estimated cost for the remaining {remaining} pages with batches (half price): "
              f"${per_page * remaining / 2:,.2f}")


def cmd_submit(conn, args) -> None:
    if submit(conn, limit=args.limit):
        print("Batches usually finish within an hour. Then run: python -m hmc.ingest collect")


def cmd_collect(conn, args) -> None:
    if not pending_batches(conn):
        print("No batches pending.")
    collect(conn, no_retry=args.no_retry)
    print(db.stats(conn))


def cmd_update(conn, args) -> None:
    new, n, cost = prepare_update(conn)
    if not n and not pending_batches(conn):
        print("\nEverything in the library has already been read. Nothing to do.")
        return
    if n:
        print(f"\n{n} new page images to read, estimated cost about ${cost:,.2f} (half-price batches).")
        if not args.yes and input("Read them now? Type Y and press Enter to go ahead: ").strip().lower() not in ("y", "yes"):
            print("Stopped. Nothing was sent and nothing was charged.")
            return
    res = finish_update(conn)
    print(f"\nDone: {res.pages_read} pages read, {res.recipes_added} new recipes.")
    cmd_stats(conn, args)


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
    r.add_argument("--force", action="store_true", help="re-render books that have not been sent to Claude")
    s = sub.add_parser("sample")
    s.add_argument("--pages", type=int, default=6)
    sb = sub.add_parser("submit")
    sb.add_argument("--limit", type=int, default=0, help="only submit this many pages")
    c = sub.add_parser("collect")
    c.add_argument("--no-retry", action="store_true", help="mark failed pages as error instead of re-queueing")
    u = sub.add_parser("update", help="find, render and read new books in one go")
    u.add_argument("--yes", action="store_true", help="don't ask before spending")
    sub.add_parser("rescreen")
    sub.add_parser("stats")
    args = ap.parse_args(argv)
    conn = db.connect()
    globals()[f"cmd_{args.cmd}"](conn, args)


if __name__ == "__main__":
    main()
