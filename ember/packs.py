"""A search index of the PDF books inside Nomad's library packs (medicine, water, survival, food, knots).

Kiwix can show these PDFs but cannot search inside them, and Nomad does not index them. `ember index-packs`
reads them once, through Kiwix, into library/packs.db in Ember's data folder. It adds nothing to Nomad.
Scanned pages hold no text, so those books are listed as skipped.
"""

from __future__ import annotations

import ast
import hashlib
import logging
import os
import re
import sqlite3
import subprocess  # nosec B404  # fixed pdftotext command, no shell
import threading
import time
import urllib.parse
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from ember.httpjson import call_bytes, call_text
from ember.kiwix import Book, Kiwix, passages

LOG = logging.getLogger("ember.packs")

MAX_PDF_BYTES = 120_000_000
MAX_FILES = 2_000
MAX_PAGES = 3_000
FETCH_SEC = 60
READ_SEC = 120
MIN_PAGE_CHARS = 80
MIN_TEXT_CHARS = 400
FOUND = 10
READERS = 6
MAX_AGE_SEC = 30 * 86_400
START_AFTER_SEC = 20
CHECK_SEC = 86_400
MAX_CHECKS = 36_500
PDFTOTEXT = "/usr/bin/pdftotext"
_LINK = re.compile(r'<a\b[^>]*href="([^":?#]{1,200}\.pdf)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
_SCHEMA = (
    "CREATE TABLE books(id INTEGER PRIMARY KEY, pack TEXT, title TEXT, link TEXT, sha TEXT UNIQUE)",
    "CREATE VIRTUAL TABLE pages USING fts5(text, title, book_id UNINDEXED, page UNINDEXED, tokenize='porter')",
)


def index_path(data_dir: Path) -> Path:
    return data_dir / "library" / "packs.db"


def listed(kiwix: Kiwix, book: Book, url: str) -> list[tuple[str, str]]:
    """(title, link) of each PDF in a pack, from its list of files or the links on its first page."""
    base = f"/content/{urllib.parse.quote(book.ident)}/"
    if book.name.startswith("zimgit-"):
        raw = call_text(f"{url}{base}database.js", FETCH_SEC)
        rows = ast.literal_eval(raw[raw.index("["):raw.rindex("]") + 1])
        files = [(str(r.get("ti") or name), "files/" + name) for r in rows for name in r.get("fp", [])]
    elif book.name.startswith("fas-military-medicine"):
        home = "irp.fas.org/doddir/milmed/"
        page = call_text(f"{url}{base}{home}index.html", FETCH_SEC)
        files = [(" ".join(re.sub(r"<[^>]+>", " ", text).split()) or link, home + link)
                 for link, text in _LINK.findall(page)]
    else:
        return []
    return [(title, base + urllib.parse.quote(name)) for title, name in files if name.lower().endswith(".pdf")]


def _pages(pdf: bytes) -> list[str]:
    done = subprocess.run(  # nosec B603  # noqa: S603 - fixed program and arguments
        [PDFTOTEXT, "-q", "-", "-"], input=pdf, capture_output=True, timeout=READ_SEC, check=False)
    return done.stdout.decode("utf-8", "replace").split("\f")[:MAX_PAGES]


def _read(address: str) -> tuple[list[str], str]:
    """(pages, reason it could not be read)."""
    try:
        return _pages(call_bytes(address, FETCH_SEC, MAX_PDF_BYTES)), ""
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return [], str(exc)


def _tidy(page: str) -> str:
    return "\n".join(" ".join(line.split()) for line in page.split("\n") if line.strip())


def _add(conn: sqlite3.Connection, pack: str, title: str, link: str, pages: list[str]) -> bool:
    """False when this book has no text, or is already in from another pack."""
    clean = [_tidy(p) for p in pages]
    if sum(len(p) for p in clean) < max(MIN_TEXT_CHARS, 20 * len(clean)):
        return False
    sha = hashlib.sha256("".join(clean).encode()).hexdigest()
    if conn.execute("SELECT 1 FROM books WHERE sha = ?", (sha,)).fetchone():
        return False
    row = conn.execute("INSERT INTO books(pack, title, link, sha) VALUES (?,?,?,?)", (pack, title, link, sha))
    conn.executemany(
        "INSERT INTO pages(text, title, book_id, page) VALUES (?,?,?,?)",
        [(piece, title, row.lastrowid, number) for number, page in enumerate(clean, 1)
         if len(page) >= MIN_PAGE_CHARS for piece in passages(page)])
    return True


def build(url: str, data_dir: Path) -> Iterator[str]:
    """Write a new index beside the old one, then swap it in. Yields a line for each book."""
    kiwix = Kiwix(url)
    target = index_path(data_dir)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fresh = target.with_suffix(".new")
    fresh.unlink(missing_ok=True)
    count = 0
    with closing(sqlite3.connect(fresh)) as conn:
        for sql in _SCHEMA:
            conn.execute(sql)
        jobs = [(book.title, title, link) for book in kiwix.books() for title, link in listed(kiwix, book, url)]
        with ThreadPoolExecutor(READERS) as pool:
            texts = pool.map(lambda job: _read(url + job[2]), jobs[:MAX_FILES])
            for (pack, title, link), (pages, why) in zip(jobs[:MAX_FILES], texts, strict=True):
                added = not why and _add(conn, pack, title, link, pages)
                count += added
                yield f"added    {title}" if added else f"skipped  {title} ({why or 'a scan, or a copy'})"
        conn.commit()
    if not count:
        fresh.unlink(missing_ok=True)
        raise RuntimeError("no PDF books were found, so the old index was kept")
    os.replace(fresh, target)
    yield f"{count} books indexed: {target} ({target.stat().st_size:,} bytes)"


def refresh(url: str, data_dir: Path) -> None:
    """Build the index if there is none, or if it is a month old. Trouble is logged, never raised."""
    path = index_path(data_dir)
    try:
        if path.is_file() and time.time() - path.stat().st_mtime < MAX_AGE_SEC:
            return
        for line in build(url, data_dir):
            LOG.info("PDF index: %s", line)
    except (RuntimeError, OSError, ValueError, SyntaxError, sqlite3.Error) as exc:
        LOG.warning("the PDF index was not built: %s", exc)


def keep_fresh(url: str, data_dir: Path, stop: threading.Event) -> None:
    """Runs beside the server: shortly after it starts, then once a day."""
    if stop.wait(START_AFTER_SEC):
        return
    for _ in range(MAX_CHECKS):
        refresh(url, data_dir)
        if stop.wait(CHECK_SEC):
            return


def search(data_dir: Path, terms: list[str]) -> list[dict[str, str]]:
    """The best-matching passages. An empty list when the index was never built."""
    path = index_path(data_dir)
    if not terms or not path.is_file():
        return []
    query = " OR ".join(f'"{t}"' for t in terms)
    sql = ("SELECT b.pack, b.title, b.link, p.page, p.text FROM pages p JOIN books b ON b.id = p.book_id "
           "WHERE pages MATCH ? ORDER BY bm25(pages, 1.0, 0.5) LIMIT ?")
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)) as conn:
            rows = conn.execute(sql, (query, FOUND)).fetchall()
    except sqlite3.Error as exc:
        LOG.warning("the PDF index could not be searched: %s", exc)
        return []
    return [{"source": pack, "title": f"{title}, page {page}", "path": f"{link}#page={page}", "text": text}
            for pack, title, link, page, text in rows]
