"""One ranked list of passages from everything Nomad holds.

The Qdrant index covers about a third of the books. The rest are found by Kiwix's own word search and by the PDF
index (packs.py), then scored against the question with the same embedding model, so all scores compare.
A book that Nomad indexes later moves over by itself: only books missing from the index are searched here.
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from ember import card, packs, recipes, wikipedia
from ember.gate import ollama_slot
from ember.httpjson import call_json
from ember.kiwix import Kiwix, overlap, words

LOG = logging.getLogger("ember.library")

EMBED_MODEL = "nomic-embed-text:v1.5"
PASSAGE_PREFIX = "search_document: "
EMBED_SEC = 45
FACET_SEC = 20
COVERED_FOR_SEC = 3600
MAX_SOURCES = 1_000
MIN_CHUNKS = 200  # fewer than this in the index: the book was never really read in
MAX_SCORED = 16  # scoring is the slow part
SCORED_CHARS = 600
PER_SOURCE = 4
MIN_SCORE = 0.6
PER_TITLE = 2
WORD_WEIGHT = 0.12
_FURNITURE = re.compile(
    r"Asked \w{3} \d\d '\d\d at \d\d:\d\d|Active \w{3} \d\d '\d\d at \d\d:\d\d|Viewed [\d,.kKmM]+ times?"
    r"|(edited|answered) \w{3} \d\d '\d\d at \d\d:\d\d|– [^–\n]{1,40} \w{3} \d\d '\d\d at \d\d:\d\d"
    r"|Skip navigation Official websites use \.gov.{0,260}?official websites\."
    r"|Written By: .{0,60}? Comments: \d+", re.DOTALL)
# Games and test material that use the same words as real advice.
_NOT_ADVICE = re.compile(r"\b(minecraft|runescape|video game|walkthrough|\(album\)|\(film\)|\(song\)|\(band\)"
                         r"|disambiguation)", re.IGNORECASE)


class Library:
    def __init__(self, ollama_url: str, qdrant_url: str, kiwix_url: str, data_dir: Path, collection: str) -> None:
        self._ollama = ollama_url
        self._facet = f"{qdrant_url}/collections/{collection}/facet"
        self._kiwix = Kiwix(kiwix_url)
        self._data_dir = data_dir
        self._lock = threading.Lock()
        self._covered: set[str] = set()
        self._covered_at = 0.0

    def covered(self) -> set[str]:
        """Ids of the books that the Qdrant index already holds."""
        with self._lock:
            if self._covered and time.monotonic() - self._covered_at < COVERED_FOR_SEC:
                return self._covered
        hits = call_json(self._facet, {"key": "source", "limit": MAX_SOURCES, "exact": False}, FACET_SEC)
        rows = (hits.get("result") or {}).get("hits") or []
        found = {Path(str(r.get("value"))).stem for r in rows if int(r.get("count") or 0) >= MIN_CHUNKS}
        with self._lock:
            self._covered, self._covered_at = found, time.monotonic()
        return found

    def direct(self, question: str) -> list[dict[str, Any]]:
        """The Wikipedia article a general-knowledge question is about, found by title."""
        return wikipedia.lookup(self._kiwix, question)

    def recipe(self, question: str) -> list[dict[str, Any]]:
        """The recipe a question asks for by name."""
        return recipes.lookup(self._kiwix, question)

    def search(self, question: str, vector: list[float]) -> list[dict[str, Any]]:
        """Scored passages from outside the index. A part that does not answer is left out, never fatal."""
        found: list[dict[str, str]] = packs.search(self._data_dir, words(question))
        try:
            found += self._kiwix.search(question, self.covered())
        except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
            LOG.warning("the wider library search failed: %s", exc)
        keep = _likely(found, words(question))
        if not keep:
            return []
        try:
            scores = self._score(keep, vector)
        except (RuntimeError, ValueError) as exc:
            LOG.warning("the wider library results could not be ranked: %s", exc)
            return []
        return [{"rank": 0, "score": round(s, 4), "section": "", **f}
                for f, s in zip(keep, scores, strict=True) if s >= MIN_SCORE]

    def _score(self, items: list[dict[str, str]], vector: list[float]) -> list[float]:
        texts = [f"{PASSAGE_PREFIX}{i['title']}\n{i['text'][:SCORED_CHARS]}" for i in items]
        with ollama_slot():
            data = call_json(f"{self._ollama}/api/embed",
                             {"model": EMBED_MODEL, "input": texts, "keep_alive": "5m", "options": card.SEARCH},
                             EMBED_SEC)
        rows = data.get("embeddings")
        if not isinstance(rows, list) or len(rows) != len(items):
            raise RuntimeError("the embedding model returned the wrong number of results")
        return [_cosine(vector, [float(v) for v in row]) for row in rows]


def _likely(found: list[dict[str, str]], terms: list[str]) -> list[dict[str, str]]:
    """The passages that share the most words with the question, a few from each source."""
    used: dict[str, int] = {}
    out = []
    for item in sorted(found, key=lambda f: -overlap(terms, f"{f['title']} {f['text']}")):
        source = item["source"]
        if used.get(source, 0) >= PER_SOURCE or _NOT_ADVICE.search(f"{item['title']} {item['path']}"):
            continue
        used[source] = used.get(source, 0) + 1
        out.append(item)
    return out[:MAX_SCORED]


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise RuntimeError("unexpected embedding size")
    size = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / size if size else 0.0


def tidy(text: str) -> str:
    """Without the page furniture (dates, view counts, site banners) that uses up a small model's reading room."""
    return _FURNITURE.sub(" ", text).strip()


_FALLOUT = re.compile(r"\b(radioactiv\w*|fallout|radiation|nuclear)\b", re.IGNORECASE)
_ELSEWHERE = 0.08  # army manuals on eating after a nuclear blast outrank plain ones on eating at all


def _other_situation(question: str, item: dict[str, Any]) -> float:
    """A little off for a passage about a disaster the question does not mention."""
    return _ELSEWHERE if _FALLOUT.search(str(item.get("text"))) and not _FALLOUT.search(question) else 0.0


def merge(question: str, first: list[dict[str, Any]], more: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Best first, with at most two passages from one article or book page.

    A page about the right car but the wrong job scores as high as the right page, so a passage is ranked a little
    lower for each of the question's words it lacks. The score shown stays the plain one.
    """
    terms = words(question)
    most = overlap(terms, " ".join(terms)) or 1.0
    for item in (*first, *more):
        item["text"] = tidy(str(item.get("text") or ""))

    def worth(item: dict[str, Any]) -> float:
        shared = overlap(terms, f"{item.get('title')} {item.get('text')}") / most
        return float(item.get("score") or 0.0) + float(item.get("lift") or 0.0) + WORD_WEIGHT * shared

    ranked = sorted([*first, *more], key=lambda i: _other_situation(question, i) - worth(i))
    seen: dict[str, int] = {}
    out = []
    for item in ranked:
        title = str(item.get("title") or "")
        key = f"{item.get('source')}|{title}" if title != "Untitled" else str(item.get("text"))[:80]
        if seen.get(key, 0) < PER_TITLE:
            seen[key] = seen.get(key, 0) + 1
            out.append(item)
    return out
