"""Find a recipe by the name of the dish.

The meaning search does not know rare names: it answered "pork sinigang" with carnitas while the library held a page
called Sinigang. Code takes the words of the question and looks for a cookbook page whose whole title is among them.
"""

from __future__ import annotations

import logging
import re
import urllib.parse
from typing import Any

from ember.kiwix import Book, Kiwix, plain, words

LOG = logging.getLogger("ember.recipes")

BOOK_NAMES = ("wikibooks_en_all",)
PREFIX = "Cookbook:"
MAX_WORDS = 5
MAX_PAGES = 4
CANDIDATES = 20
MAX_CHARS = 3_200

_COOKS = re.compile(r"\b(?:recipes?|cook\w*|mak(?:e|ing)|bak(?:e|ing)|fry\w*|roast\w*|grill\w*|prepare|simmer|stew)\b")
# Words of the asking, not of the dish.
_ASKING = frozenset((
    "make", "making", "cook", "cooking", "cooked", "recipe", "recipes", "bake", "baking", "prepare", "home", "homemade",
    "good", "best", "easy", "simple", "quick", "tell", "give", "show", "want", "need", "way", "scratch", "some", "how",
    "please", "like", "dinner", "lunch", "breakfast", "supper", "tonight", "with", "for", "and", "the", "from", "real",
))
_START = re.compile(r"^ingredients?\b", re.IGNORECASE | re.MULTILINE)
_STEPS = re.compile(r"^(?:procedure|directions|preparation|method|instructions)\b", re.IGNORECASE | re.MULTILINE)
_END = re.compile(r"^(?:notes?,? tips|see also|external links|references|warnings|this article is issued)\b",
                  re.IGNORECASE | re.MULTILINE)


def _one(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _dish(question: str) -> list[str]:
    text = " ".join((question or "").casefold().split())
    if not _COOKS.search(text):
        return []
    return [w for w in words(text) if w not in _ASKING][:MAX_WORDS]


def _pages(kiwix: Kiwix, book: Book, dish: list[str]) -> list[tuple[str, str]]:
    """(title, path) of the cookbook pages named with nothing but words of the question. The fullest match first."""
    asked, found = {_one(w) for w in dish}, {}
    for word in dish:
        for title, path in kiwix.suggest(book, word, CANDIDATES):
            name = re.sub(r"\(.*?\)", " ", title.removeprefix(PREFIX)).casefold()
            parts = {_one(w) for w in re.findall(r"[a-z0-9]+", name)} - _ASKING
            if title.startswith(PREFIX) and parts and parts <= asked:
                found[path] = (len(parts), len(name), title)
    best = sorted(found.items(), key=lambda item: item[1][:2], reverse=True)
    return [(title, path) for path, (_, _, title) in best[:MAX_PAGES]]


def _recipe(page: str) -> str:
    """The ingredients and the steps, or "" for a page that only describes a food."""
    text = plain(page)
    start = _START.search(text)
    if start is None or not _STEPS.search(text, start.end()):
        return ""
    end = _END.search(text, start.end())
    return text[start.start():end.start() if end else len(text)][:MAX_CHARS].rstrip()


def lookup(kiwix: Kiwix, question: str) -> list[dict[str, Any]]:
    """The recipe that was asked for by name. Never fatal: [] when there is none."""
    dish = _dish(question)
    if not dish:
        return []
    try:
        book = next((b for b in kiwix.books() if b.name in BOOK_NAMES), None)
        for title, path in _pages(kiwix, book, dish) if book is not None else []:
            link = f"/content/{urllib.parse.quote(book.ident)}/{path}" if book else ""
            text = _recipe(kiwix.page(link))
            if text:
                return [{"rank": 0, "score": 1.0, "section": "recipe", "source": "Wikibooks Cookbook",
                         "title": title.removeprefix(PREFIX), "path": link, "text": text}]
    except (RuntimeError, ValueError) as exc:
        LOG.warning("the recipe lookup failed: %s", exc)
    return []
