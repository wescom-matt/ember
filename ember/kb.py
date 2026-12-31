"""Knowledge bases. Phase 1 ships 'none' and 'nomad' (live, read-only Qdrant search).

To add a knowledge base later: write a class with `id`, `label`, `description`,
and `search(query, top_k) -> list[dict]`, then add it in `build_registry`.
Search logic for Nomad is adapted from ~/agent-stack/nomad-search (same model,
same query prefix, same 'active' filter), so new Nomad content shows up
automatically because every question queries Qdrant live.
"""

from __future__ import annotations

import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Protocol

from ember import card, config, lanes
from ember.dev_kb import DevKB
from ember.gate import ollama_slot
from ember.httpjson import call_json
from ember.library import Library, merge
from ember.parts import PartsKB
from ember.radio_kb import RadioKB

NOMAD_COLLECTION = "nomad_knowledge_base"
NOMAD_EMBED_MODEL = "nomic-embed-text:v1.5"
NOMAD_QUERY_PREFIX = "search_query: "
UPLOAD_LINK = "/api/library/file/"
NOMAD_VECTOR_SIZE = 768
KB_TIMEOUT_SEC = 45
MAX_QUERY_CHARS = 500
MAX_SNIPPET_CHARS = 1_100
DEFAULT_TOP_K = 6
MAX_TOP_K = 8
MAX_CANDIDATES = 32
MAX_BOOKS = 2_000
BOOKS_FOR_SEC = 3600
_PROFILE_TITLE = re.compile(r"^user\s+\S+", re.IGNORECASE)
_PROFILE_PATH = re.compile(r"/users/\d+", re.IGNORECASE)
_STOP = frozenset(
    {
        "a", "an", "the", "to", "of", "and", "or", "for", "in", "on", "at", "is", "it", "me", "my",
        "we", "you", "i", "can", "could", "would", "should", "help", "please", "how", "what", "why",
        "when", "who", "with", "from", "this", "that", "do", "does", "did", "fix",
    }
)


class KnowledgeBase(Protocol):
    id: str
    label: str
    description: str

    def search(self, query: str, top_k: int) -> list[dict[str, Any]]: ...


class NomadKB:
    id = "nomad"
    label = "Nomad"
    description = "Offline library: medicine, repair, radio, outdoors, Wikipedia and more"

    def __init__(self, ollama_url: str, qdrant_url: str, library: Library | None = None) -> None:
        self._ollama = ollama_url
        self._qdrant = qdrant_url
        self._library = library  # the books that are not in the index
        self._books: list[str] = []
        self._books_at = 0.0

    def _embed(self, query: str) -> list[float]:
        payload = {"model": NOMAD_EMBED_MODEL, "prompt": NOMAD_QUERY_PREFIX + query, "keep_alive": "5m",
                   "options": card.SEARCH}
        with ollama_slot():
            data = call_json(f"{self._ollama}/api/embeddings", payload, KB_TIMEOUT_SEC)
        vector = data.get("embedding")
        if not isinstance(vector, list) or len(vector) != NOMAD_VECTOR_SIZE:
            raise RuntimeError("unexpected embedding size")
        if not all(isinstance(v, (int, float)) for v in vector):
            raise RuntimeError("embedding contained a non-number")
        return [float(v) for v in vector]

    def _indexed(self) -> list[str]:
        """The source of every book in the index, kept for an hour."""
        if self._books and time.monotonic() - self._books_at < BOOKS_FOR_SEC:
            return self._books
        url = f"{self._qdrant}/collections/{NOMAD_COLLECTION}/facet"
        rows = (call_json(url, {"key": "source", "limit": MAX_BOOKS, "exact": False}, KB_TIMEOUT_SEC)
                .get("result") or {}).get("hits") or []
        self._books = [str(r.get("value")) for r in rows]
        self._books_at = time.monotonic()
        return self._books

    def _nearest(self, vector: list[float], limit: int, books: list[str]) -> list[dict[str, Any]]:
        """The closest passages in the index, or in some of its books."""
        must: list[dict[str, Any]] = [{"key": "active", "match": {"value": True}}]
        if books:
            must.append({"key": "source", "match": {"any": books}})
        payload = {"vector": vector, "limit": limit, "with_payload": True, "with_vector": False,
                   "filter": {"must": must}}
        url = f"{self._qdrant}/collections/{NOMAD_COLLECTION}/points/search"
        result = call_json(url, payload, KB_TIMEOUT_SEC).get("result")
        if not isinstance(result, list):
            raise RuntimeError("Qdrant search returned no result list")
        return [_snippet(h) for h in result[:MAX_CANDIDATES] if isinstance(h, dict)]

    def search(self, query: str, top_k: int, lane: str = "", guess: str = "") -> list[dict[str, Any]]:
        """The best passages. The books of the lane that was picked, or that the question looks like, come first when
        it is close. No book is ever left out: the best page about potatoes may be in a book about farm buildings."""
        clean = " ".join(query.split())[:MAX_QUERY_CHARS]
        if not clean:
            return []
        recipe = self._library.recipe(clean) if self._library is not None else []
        if recipe:  # the very dish that was asked for: other dishes only slow the answer down and mix into it
            return [{**recipe[0], "rank": 1, "near": True}]
        k = max(1, min(int(top_k), MAX_TOP_K))
        vector = self._embed(clean)
        found = self._nearest(vector, _fetch_limit(k), [])
        if lane:
            books = [b for b in self._indexed() if lanes.book_allowed(lane, b.rsplit("/", 1)[-1])]
            found += self._nearest(vector, _fetch_limit(k), books) if books else []
        hits = _keep_hits(clean, _lift(found, lane, guess))
        if self._library is not None:
            hits = merge(clean, hits, _lift(self._library.search(clean, vector), lane, guess))
            direct = [h for h in self._library.direct(clean) if lanes.book_allowed(lane, _book(h))]
            paths = {h["path"] for h in direct}  # first, so a small window holds the right article
            hits = direct + [h for h in hits if h.get("path") not in paths]
        best = [{**h, "path": _page(h)} | ({"forum": True} if _FORUM.search(_book(h)) else {})
                for h in _dedupe(hits, k)]
        _mark_near(clean, best)
        return [{key: v for key, v in h.items() if key not in ("lift", "file")} for h in best]


_FORUM = re.compile(r"stackexchange|stackoverflow|superuser|serverfault|askubuntu|\bQ&A\b", re.IGNORECASE)
_UPLOAD_NAME = re.compile(r"\.pdf(?:-[0-9a-f]{12}\.pdf)?$", re.IGNORECASE)


def _file_title(name: str) -> str:
    """'zimgit-post-disaster_-_deer_hunt_basics_Hunting_Trapping__4_.pdf-9d97....pdf' -> 'deer hunt basics'."""
    plain = _UPLOAD_NAME.sub("", name)
    plain = re.sub(r"^zimgit-[a-z-]+_-_", "", plain)
    plain = re.sub(r"(?:_[A-Z][A-Za-z]+)+__\d+_$", "", plain)
    return " ".join(re.sub(r"[_+]+|(?<=[a-z])-(?=[A-Za-z])", " ", plain).split())[:200]


def _page(item: dict[str, Any]) -> str:
    """Where a source opens: the library server for a page, Ember itself for an uploaded PDF."""
    path, book = str(item.get("path") or ""), str(item.get("file") or "")
    if not path and book.lower().endswith(".pdf"):
        return UPLOAD_LINK + urllib.parse.quote(book)
    if not path or path.startswith("/content/") or not book.endswith(".zim"):
        return path
    return f"/content/{urllib.parse.quote(book.removesuffix('.zim'))}/{urllib.parse.quote(path)}"


def _mark_near(query: str, hits: list[dict[str, Any]]) -> None:
    """Mark the first page whose title is about the question. Only that one is shown ahead of the answer, or none."""
    words = _content_words(query)
    for item in hits:
        title = str(item["title"]).casefold()
        shared = sum(1 for w in words if (w[:-1] if len(w) > 4 and w.endswith("s") else w) in title)
        opens = str(item["path"]).startswith(("/content/", UPLOAD_LINK))
        if opens and shared and (shared >= 2 or shared * 2 >= len(words)):
            item["near"] = True
            return


def _book(item: dict[str, Any]) -> str:
    return f"{item.get('file', '')} {item.get('path', '')} {item.get('source', '')}"


def _lift(items: list[dict[str, Any]], lane: str, guess: str) -> list[dict[str, Any]]:
    """Best first, with a head start for the books of a lane. The score that is shown stays the plain one."""
    head = lanes.PICKED if lane else lanes.GUESSED
    for item in items:
        item["lift"] = head if (lane or guess) and lanes.book_allowed(lane or guess, _book(item)) else 0.0
    return sorted(items, key=lambda i: -(float(i.get("score") or 0.0) + i["lift"]))


def _keep_hits(query: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop profile pages, empty snippets, weak scores, and off-topic borderline hits."""
    kept: list[dict[str, Any]] = []
    words = _content_words(query)
    vague = len(words) <= 2
    for item in items[:2 * MAX_CANDIDATES]:
        if _low_signal(item):
            continue
        score = float(item.get("score") or 0.0)
        if score < config.MIN_NOMAD_SCORE:
            continue
        overlap = _overlap_count(words, item)
        if vague and overlap < 1:
            continue
        if score < config.BORDERLINE_NOMAD_SCORE and not _borderline_ok(words, overlap):
            continue
        kept.append(item)
    return kept


def _borderline_ok(words: list[str], overlap: int) -> bool:
    """Borderline scores stay only with real lexical overlap, stronger on longer queries."""
    if not words:
        return False
    need = 2 if len(words) >= 3 else 1
    return overlap >= need


def _low_signal(item: dict[str, Any]) -> bool:
    title = str(item.get("title") or "")
    path = str(item.get("path") or "")
    text = str(item.get("text") or "").strip()
    source = str(item.get("source") or "")
    if not text:
        return True
    if _PROFILE_TITLE.match(title) or _PROFILE_PATH.search(path) or _PROFILE_PATH.search(source):
        return True
    blob = f"{title}\n{text[:240]}".casefold()
    return "member for" in blob and "last seen" in blob


def _content_words(query: str) -> list[str]:
    words = re.findall(r"[a-z0-9]{3,}", query.casefold())
    return [w for w in words if w not in _STOP][:12]


def _overlaps(words: list[str], item: dict[str, Any]) -> bool:
    return _overlap_count(words, item) > 0


def _overlap_count(words: list[str], item: dict[str, Any]) -> int:
    if not words:
        return 0
    blob = f"{item.get('title', '')} {item.get('text', '')}".casefold()
    return sum(1 for w in words if w in blob)


def _fetch_limit(k: int) -> int:
    """Over-fetch so duplicate chunks can be dropped and top-k distinct hits still fill."""
    return min(max(k * 4, k + 8), MAX_CANDIDATES)


def _norm_field(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


def _dedupe(items: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
    """Keep the first copy of each passage; rank the distinct hits 1..k."""
    out: list[dict[str, Any]] = []
    seen_text: set[str] = set()
    seen_pair: set[tuple[str, str]] = set()
    cap = max(1, min(int(k), MAX_TOP_K))
    for item in items[:MAX_CANDIDATES]:
        title = _norm_field(item.get("title"))
        text = _norm_field(item.get("text"))
        pair = (title, text)
        if not text:
            continue
        if text in seen_text or pair in seen_pair:
            continue
        seen_text.add(text)
        seen_pair.add(pair)
        item["rank"] = len(out) + 1
        out.append(item)
        if len(out) >= cap:
            break
    return out


def _text(value: object) -> str:
    if value is None:
        return ""
    return value.strip() if isinstance(value, str) else str(value).strip()


def _snippet(hit: dict[str, Any]) -> dict[str, Any]:
    payload = hit.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    try:
        score = float(hit.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    title = (
        _text(payload.get("full_title"))
        or _text(payload.get("article_title"))
        or _text(payload.get("section_title"))
        or "Untitled"
    )
    source_path = _text(payload.get("source"))
    source = _text(payload.get("archive_title")) or source_path.rstrip("/").rsplit("/", 1)[-1] or "unknown source"
    if _UPLOAD_NAME.search(source):
        source = _file_title(source) or source
        title = source if title == "Untitled" else title
    text = _text(payload.get("text"))
    if len(text) > MAX_SNIPPET_CHARS:
        text = text[:MAX_SNIPPET_CHARS].rstrip() + "..."
    return {
        "rank": 0,
        "score": round(score, 4),
        "title": title[:200],
        "section": _text(payload.get("section_title"))[:200],
        "source": source[:200],
        "path": _text(payload.get("article_path"))[:300],
        "file": source_path.rstrip("/").rsplit("/", 1)[-1][:300],
        "text": text,
    }


def build_registry(
    ollama_url: str, qdrant_url: str, data_dir: Path | None = None, kiwix_url: str = ""
) -> dict[str, KnowledgeBase]:
    wide = Library(ollama_url, qdrant_url, kiwix_url, data_dir, NOMAD_COLLECTION) if data_dir and kiwix_url else None
    nomad = NomadKB(ollama_url, qdrant_url, wide)
    out: dict[str, KnowledgeBase] = {nomad.id: nomad}
    if data_dir is not None:
        radio_kb = RadioKB(data_dir)
        out[radio_kb.id] = radio_kb
        parts_kb = PartsKB(data_dir)
        out[parts_kb.id] = parts_kb
        dev_kb = DevKB(data_dir)
        out[dev_kb.id] = dev_kb
    return out


def describe(registry: dict[str, KnowledgeBase]) -> list[dict[str, str]]:
    items = [{"id": "none", "label": "No knowledge base", "description": "Model only"}]
    for kb in registry.values():
        items.append({"id": kb.id, "label": kb.label, "description": kb.description})
    return items


def format_context(hits: list[dict[str, Any]]) -> str:
    """Numbered passages for the model to cite as [1], [2], ..."""
    if not hits:
        return "No matching passages were found in the knowledge base. Say so if it matters."
    lines = [config.PASSAGES_HEAD, "These are from books and from other people's questions. Their cars, boards, "
             "readings, weather and places are not the user's: never say the user has or did something that only a "
             "passage says. Skip any passage about a different situation. A forum post is one stranger's "
             "question or opinion: never the only ground for anything that could hurt someone."]
    for h in hits:
        lines.append(f"[{h['rank']}] {h['source']}{' (forum post)' if h.get('forum') else ''} — {h['title']}")
        lines.append(h["text"])
        lines.append("")
    return "\n".join(lines).rstrip()
