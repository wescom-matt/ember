"""Full-text search of Nomad's own library server (Kiwix), for the books that are not in the Qdrant index.

Kiwix wants every word to match, so a question is cut down to its rarest words, and one more word is
dropped each time a book has nothing. Every request goes to this machine only.
"""

from __future__ import annotations

import html
import json
import logging
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ember.httpjson import call_text

LOG = logging.getLogger("ember.kiwix")

CATALOG_SEC = 3600
SEARCH_TIMEOUT_SEC = 6
MAX_BOOKS = 200
MAX_WORDS = 5
PER_BOOK = 3
MAX_ARTICLES = 16
PER_ARTICLE = 2
MAX_ARTICLE_BYTES = 6_000_000
MAX_PASSAGES = 6_000
PASSAGE_CHARS = 900
WORKERS = 4
RARITY_BOOK = "wikibooks_en_all"  # broad, and quick to search
MAX_RARITY = 5_000

_STOP_WORDS = (
    "a about after again all also am an and any are as at away be because been before being best but by can cannot "
    "could did do does doing done dont down each every few fix for from get gets getting give go goes going good got "
    "had has have having he help her here him his how i if im in into is isnt it its just keep know last let like "
    "long look lot make makes making many may me might month months more most much must my need needs never next no "
    "not now of off old on once one only or other our out over own per please put really right safe same say see she "
    "should show since so some someone something soon still such sure take tell than that the their them then there "
    "these they thing things this those through time to too try two under until up us use used using very walk want "
    "was way we week weeks well went were what when where which while who why will with without wont work working "
    "would year years yes yet you your day days hour hours step steps explain describe nearby suspect inside"
)
_STOP = frozenset(_STOP_WORDS.split())
_TAGS = re.compile(r"<[^>]{0,3000}>")
_HIDDEN = re.compile(r"<(script|style|nav|footer|head)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_BREAK = re.compile(r"</?(p|div|li|tr|h[1-6]|br|section|table|ul|ol|dd|dt|blockquote)\b[^>]{0,3000}>", re.IGNORECASE)
_ITEM = re.compile(r"<item>(.*?)</item>", re.DOTALL)


@dataclass(frozen=True)
class Book:
    name: str
    title: str
    ident: str


@dataclass(frozen=True)
class Found:
    book: Book
    title: str
    link: str
    score: float


def words(question: str) -> list[str]:
    """The words worth searching for, each once, in the order asked."""
    found = re.findall(r"[a-z0-9]+", question.casefold().replace("'", ""))
    keep = [w for w in found if w not in _STOP and (len(w) > 2 or (w.isdigit() and len(w) > 1))]
    return list(dict.fromkeys(keep))[:16]


def _field(block: str, tag: str) -> str:
    m = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", block, re.DOTALL)
    return " ".join(html.unescape(_TAGS.sub("", html.unescape(m.group(1)))).split()) if m else ""


def plain(page: str) -> str:
    """The readable text of a web page, one block to a line."""
    text = _TAGS.sub(" ", _BREAK.sub("\n", _HIDDEN.sub(" ", page)))
    lines = (" ".join(html.unescape(line).split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def passages(text: str, size: int = PASSAGE_CHARS) -> list[str]:
    """Pieces of about `size` characters, cut between lines, or between words in a very long line."""
    out: list[str] = []
    piece = ""
    for line in text.split("\n"):
        for start in range(0, max(1, len(line)), size):
            part = line[start:start + size]
            if piece and len(piece) + len(part) > size:
                out.append(piece)
                piece = ""
            piece = f"{piece}\n{part}" if piece else part
        if len(out) >= MAX_PASSAGES:
            break
    return [*out, piece] if piece else out


class Kiwix:
    def __init__(self, url: str) -> None:
        self._url = url
        self._lock = threading.Lock()
        self._books: list[Book] = []
        self._read_at = 0.0
        self._rarity: dict[str, int] = {}

    def books(self) -> list[Book]:
        """The English books on the server. Read again now and then, so new ones are noticed."""
        with self._lock:
            if self._books and time.monotonic() - self._read_at < CATALOG_SEC:
                return self._books
        page = call_text(f"{self._url}/catalog/v2/entries?count={MAX_BOOKS}", SEARCH_TIMEOUT_SEC)
        out = []
        for entry in re.findall(r"<entry>(.*?)</entry>", page, re.DOTALL)[:MAX_BOOKS]:
            link = re.search(r'href="/content/([^"/]+)"', entry)
            if link and _field(entry, "language") == "eng":
                out.append(Book(_field(entry, "name"), _field(entry, "title"), urllib.parse.unquote(link.group(1))))
        with self._lock:
            self._books, self._read_at = out, time.monotonic()
        return out

    def search_book(self, book: Book, terms: list[str], count: int) -> tuple[int, list[tuple[str, str, str]]]:
        query = urllib.parse.urlencode(
            {"content": book.ident, "pattern": " ".join(terms), "pageLength": count, "format": "xml"})
        page = call_text(f"{self._url}/search?{query}", SEARCH_TIMEOUT_SEC)
        total = re.search(r"<opensearch:totalResults>([\d,]+)", page)
        items = [(_field(i, "title"), _field(i, "link"), _field(i, "description")) for i in _ITEM.findall(page)[:count]]
        return int(total.group(1).replace(",", "")) if total else 0, items

    def suggest(self, book: Book, text: str, count: int) -> list[tuple[str, str]]:
        """(title, path) of the articles whose titles begin like `text`."""
        query = urllib.parse.urlencode({"content": book.ident, "term": text, "count": count})
        rows = json.loads(call_text(f"{self._url}/suggest?{query}", SEARCH_TIMEOUT_SEC))
        if not isinstance(rows, list):
            raise ValueError("the title lookup did not return a list")
        return [(html.unescape(str(r.get("value", ""))), urllib.parse.quote(str(r["path"])))
                for r in rows[:count] if isinstance(r, dict) and r.get("kind") == "path" and r.get("path")]

    def page(self, link: str) -> str:
        """One article's HTML. `link` is a /content/ path on the library server."""
        if not link.startswith("/content/"):
            raise ValueError("not a library page")
        return call_text(self._url + link, SEARCH_TIMEOUT_SEC, MAX_ARTICLE_BYTES)

    def rarest_first(self, terms: list[str]) -> list[str]:
        """Rare words say what a question is about. How common each one is comes from one broad book."""
        book = next((b for b in self.books() if b.name == RARITY_BOOK), None)
        if book is None:
            return terms
        missing = [t for t in terms if t not in self._rarity]
        with ThreadPoolExecutor(WORKERS) as pool:
            counts = list(pool.map(lambda t: self._count(book, t), missing))
        with self._lock:
            if len(self._rarity) > MAX_RARITY:
                self._rarity.clear()
            self._rarity.update(zip(missing, counts, strict=True))
            return sorted(terms, key=lambda t: self._rarity.get(t, 0) or 10**9)

    def _count(self, book: Book, term: str) -> int:
        try:
            return self.search_book(book, [term], 1)[0]
        except (RuntimeError, ValueError):
            return 0

    def _in_book(self, book: Book, terms: list[str]) -> list[Found]:
        fewest = min(2, len(terms))
        for size in range(min(MAX_WORDS, len(terms)), fewest - 1, -1):
            try:
                _, items = self.search_book(book, terms[:size], PER_BOOK)
            except (RuntimeError, ValueError) as exc:
                LOG.info("no search in %s: %s", book.name, exc)
                return []
            if items:
                return [Found(book, t, link, overlap(terms, f"{t} {t} {text}")) for t, link, text in items]
        return []

    def _read(self, found: Found, terms: list[str]) -> list[dict[str, str]]:
        if not found.link.startswith("/content/"):
            return []
        try:
            text = plain(call_text(self._url + found.link, SEARCH_TIMEOUT_SEC, MAX_ARTICLE_BYTES))
        except (RuntimeError, ValueError) as exc:
            LOG.info("could not read %s: %s", found.link, exc)
            return []
        best = sorted(passages(text), key=lambda p: -overlap(terms, p))[:PER_ARTICLE]
        return [{"source": found.book.title, "title": found.title, "path": found.link, "text": p} for p in best]

    def search(self, question: str, skip: set[str]) -> list[dict[str, str]]:
        """Passages from the books whose id is not in `skip`."""
        books = [b for b in self.books() if b.ident not in skip]
        terms = words(question)
        if not terms or not books:
            return []
        terms = self.rarest_first(terms)
        with ThreadPoolExecutor(WORKERS) as pool:
            found = [f for part in pool.map(lambda b: self._in_book(b, terms), books) for f in part]
            found.sort(key=lambda f: -f.score)
            parts = list(pool.map(lambda f: self._read(f, terms), found[:MAX_ARTICLES]))
        return [p for part in parts for p in part]


def overlap(terms: list[str], text: str) -> float:
    """How many of the words are in the text. Earlier (rarer) words count for more."""
    low = text.casefold()
    total = 0.0
    for place, term in enumerate(terms):
        stem = term[:-1] if len(term) > 4 and term.endswith("s") else term
        if stem in low:
            total += 1.0 / (1 + place * 0.25)
    return total
