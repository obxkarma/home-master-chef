"""SQLite storage for books, page images, extracted recipes and their screening results."""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from . import config
from .rules import AUDIENCES, screen_recipe

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    pdf_path TEXT NOT NULL UNIQUE,
    pdf_pages INTEGER NOT NULL,
    fingerprint TEXT,          -- size + hash of the start and end of the file; spots a moved or renamed PDF
    rendered INTEGER           -- NULL (older databases) / 0 rendering started / 1 finished
);
-- One row per page image. A two-page spread in the PDF becomes two rows (half = 'L' / 'R').
CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY,
    book_id INTEGER NOT NULL REFERENCES books(id),
    seq INTEGER NOT NULL,            -- reading order within the book
    pdf_page INTEGER NOT NULL,       -- 1-based page in the PDF file
    half TEXT NOT NULL DEFAULT '',   -- '', 'L' or 'R'
    image_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',  -- new | submitted | done | error
    batch_id TEXT,
    printed_page TEXT,
    error TEXT,
    UNIQUE(book_id, seq)
);
CREATE TABLE IF NOT EXISTS recipes (
    id INTEGER PRIMARY KEY,
    page_id INTEGER NOT NULL REFERENCES pages(id),
    book_id INTEGER NOT NULL REFERENCES books(id),
    title TEXT NOT NULL,
    original_title TEXT,
    printed_page TEXT,
    cuisine TEXT,
    course TEXT,
    occasions TEXT,      -- JSON list
    servings TEXT,
    total_time TEXT,
    ingredients TEXT,    -- JSON list of strings
    steps TEXT,          -- JSON list of strings
    notes TEXT,
    protein TEXT,
    vegetarian INTEGER,
    allergen_flags TEXT, -- JSON list
    keywords TEXT
);
CREATE TABLE IF NOT EXISTS screens (
    recipe_id INTEGER NOT NULL REFERENCES recipes(id),
    audience TEXT NOT NULL,
    status TEXT NOT NULL,   -- safe | swap | blocked
    detail TEXT NOT NULL,   -- JSON from rules.Screen.to_dict()
    PRIMARY KEY (recipe_id, audience)
);
CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'submitted',  -- submitted | collected
    request_count INTEGER
);
CREATE VIRTUAL TABLE IF NOT EXISTS recipes_fts USING fts5(
    title, cuisine, course, occasions, ingredients, keywords, notes,
    content='recipes', content_rowid='id', tokenize='porter unicode61'
);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns that databases created by older versions don't have."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(books)")}
    for col, decl in (("fingerprint", "TEXT"), ("rendered", "INTEGER")):
        if col not in cols:
            conn.execute(f"ALTER TABLE books ADD COLUMN {col} {decl}")
    conn.commit()


def _fts_row(conn: sqlite3.Connection, rid: int) -> None:
    r = conn.execute("SELECT * FROM recipes WHERE id = ?", (rid,)).fetchone()
    conn.execute(
        "INSERT INTO recipes_fts(rowid, title, cuisine, course, occasions, ingredients, keywords, notes) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (rid, r["title"], r["cuisine"] or "", r["course"] or "", " ".join(json.loads(r["occasions"] or "[]")),
         " ".join(json.loads(r["ingredients"] or "[]")), r["keywords"] or "", r["notes"] or ""),
    )


def save_screens(conn: sqlite3.Connection, rid: int, recipe: dict) -> None:
    for audience in AUDIENCES:
        s = screen_recipe(recipe, audience)
        conn.execute(
            "INSERT OR REPLACE INTO screens(recipe_id, audience, status, detail) VALUES (?, ?, ?, ?)",
            (rid, audience, s.status, json.dumps(s.to_dict())),
        )


def add_recipe(conn: sqlite3.Connection, page_id: int, book_id: int, rec: dict) -> int:
    cur = conn.execute(
        "INSERT INTO recipes(page_id, book_id, title, original_title, printed_page, cuisine, course, occasions,"
        " servings, total_time, ingredients, steps, notes, protein, vegetarian, allergen_flags, keywords)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (page_id, book_id, rec["title"], rec.get("original_title"), rec.get("printed_page"), rec.get("cuisine"),
         rec.get("course"), json.dumps(rec.get("occasions", [])), rec.get("servings"), rec.get("total_time"),
         json.dumps(rec.get("ingredients", [])), json.dumps(rec.get("steps", [])), rec.get("notes"),
         rec.get("protein"), int(bool(rec.get("vegetarian"))), json.dumps(rec.get("allergen_flags", [])),
         " ".join(rec.get("keywords", []))),
    )
    rid = cur.lastrowid
    _fts_row(conn, rid)
    save_screens(conn, rid, rec)
    return rid


def recipe_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in ("occasions", "ingredients", "steps", "allergen_flags"):
        d[k] = json.loads(d.get(k) or "[]")
    return d


def rescreen_all(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in conn.execute("SELECT * FROM recipes").fetchall():
        rec = recipe_dict(row)
        save_screens(conn, rec["id"], rec)
    for r in conn.execute("SELECT audience, status, COUNT(*) n FROM screens GROUP BY audience, status"):
        counts[f"{r['audience']}:{r['status']}"] = r["n"]
    conn.commit()
    return counts


def _fts_query(text: str) -> str:
    words = [w for w in re.findall(r"[\w']+", text.lower()) if len(w) > 1]
    return " OR ".join(f'"{w}"' for w in words)


def search(conn: sqlite3.Connection, query: str, audience: str, cuisine: str | None = None,
           course: str | None = None, vegetarian_only: bool = False, limit: int = 12) -> list[dict]:
    """Full-text search that ONLY returns recipes allowed for this audience."""
    if audience not in AUDIENCES:
        raise ValueError(audience)
    sql = ("SELECT r.*, b.title AS book, s.status AS screen_status, s.detail AS screen_detail "
           "FROM recipes r JOIN books b ON b.id = r.book_id "
           "JOIN screens s ON s.recipe_id = r.id AND s.audience = ? ")
    params: list = [audience]
    where = ["s.status != 'blocked'"]
    q = _fts_query(query or "")
    if q:
        sql += "JOIN recipes_fts f ON f.rowid = r.id "
        where.append("recipes_fts MATCH ?")
        params.append(q)
    if cuisine:
        where.append("LOWER(r.cuisine) LIKE ?")
        params.append(f"%{cuisine.lower()}%")
    if course:
        where.append("LOWER(r.course) LIKE ?")
        params.append(f"%{course.lower()}%")
    if vegetarian_only:
        where.append("r.vegetarian = 1")
    sql += "WHERE " + " AND ".join(where)
    sql += " ORDER BY bm25(recipes_fts) " if q else " ORDER BY RANDOM() "
    sql += "LIMIT ?"
    params.append(limit)
    out = []
    for row in conn.execute(sql, params).fetchall():
        d = recipe_dict(row)
        d["screen"] = json.loads(d.pop("screen_detail"))
        out.append(d)
    return out


def get_recipe(conn: sqlite3.Connection, recipe_id: int, audience: str) -> dict | None:
    """Return a recipe, or None if it does not exist or is blocked for this audience."""
    row = conn.execute(
        "SELECT r.*, b.title AS book, s.status AS screen_status, s.detail AS screen_detail "
        "FROM recipes r JOIN books b ON b.id = r.book_id "
        "JOIN screens s ON s.recipe_id = r.id AND s.audience = ? WHERE r.id = ?",
        (audience, recipe_id),
    ).fetchone()
    if not row or row["screen_status"] == "blocked":
        return None
    d = recipe_dict(row)
    d["screen"] = json.loads(d.pop("screen_detail"))
    return d


def stats(conn: sqlite3.Connection) -> dict:
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "books": one("SELECT COUNT(*) FROM books"),
        "pages": one("SELECT COUNT(*) FROM pages"),
        "pages_done": one("SELECT COUNT(*) FROM pages WHERE status='done'"),
        "pages_error": one("SELECT COUNT(*) FROM pages WHERE status='error'"),
        "recipes": one("SELECT COUNT(*) FROM recipes"),
        "allowed_for_both": one("SELECT COUNT(*) FROM screens WHERE audience='both' AND status!='blocked'"),
        "allowed_for_cliff": one("SELECT COUNT(*) FROM screens WHERE audience='cliff' AND status!='blocked'"),
    }
