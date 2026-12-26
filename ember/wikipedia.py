"""Look a general-knowledge question up in Wikipedia by article title, through Kiwix.

Kiwix's word search often ranks the wrong article first ("battle of hastings" gave Hopton Heath), while its title
lookup is exact. Code picks the subject out of the question, finds the article and hands over its opening and the
passage that best matches the rest of the question. No embedding model is used.
"""

from __future__ import annotations

import html
import logging
import re
from typing import Any

from ember import fieldcare
from ember.kiwix import Book, Kiwix, overlap, passages, plain, words

LOG = logging.getLogger("ember.wikipedia")

BOOK_NAMES = ("wikipedia_en_all",)
MAX_QUESTION_CHARS = 160
MAX_SUBJECT_WORDS = 6
MAX_ARTICLES = 2
CANDIDATES = 8
LEAD_CHARS = 1_200
EXTRA_CHARS = 900
MIN_PARAGRAPH_CHARS = 40

_ASKS = tuple(re.compile(p) for p in (
    r"^(?:who|what) (?:is|are|was|were) (?:(?:a|an|the) )?(?P<s>.+)$",
    r"^(?:tell me about|explain|describe|define) (?:(?:a|an|the) )?(?P<s>.+)$",
    r"^when (?:was|were|did) (?:(?:a|an|the) )?(?P<s>.+?)"
    r"(?: (?:happen|take place|start|end|begin|fought|born|die|built|invented|signed|written|founded|sink|fall"
    r"|erupt|released|discovered))?$",
    r"^where (?:is|was|are|were) (?:(?:a|an|the) )?(?P<s>.+?)(?: located)?$",
    r"^how (?:does|do) (?:(?:a|an|the) )?(?P<s>.+?) works?$",
    r"^who (?:invented|wrote|discovered|painted|founded|built) (?:(?:a|an|the) )?(?P<s>.+)$",
))
_POLITE = re.compile(r"^(?:(?:hey|hi|ok|so|please)[, ]+|can you |could you |do you know )+")
_SECOND_PART = re.compile(r"(?:,| and) (?:who|what|when|where|why|how)\b.*$")
# About the person asking, or not a thing with an article of its own.
_NOT_A_SUBJECT = re.compile(
    r"\b(my|our|your|his|her|their|i|we|me|us|you|this|that|these|those|it|best|difference|way|weather|time"
    r"|dose|dosage|wrong|happening)\b|^[\d\s.+*/x=-]+$")
_NOT_FOR_WIKIPEDIA = re.compile(r"\b(dose|dosage|how much|how many (mg|ml|drops|tablets))\b")


def subject(question: str) -> str:
    """What a general-knowledge question is about, or '' when it is not one."""
    text = " ".join((question or "").casefold().replace("\u2019", "'").split())
    if not text or len(text) > MAX_QUESTION_CHARS or _NOT_FOR_WIKIPEDIA.search(text):
        return ""
    text = re.sub(r"\b(who|what|where|when|how)'s\b", r"\1 is", text)
    text = _SECOND_PART.sub("", _POLITE.sub("", text.rstrip(" ?!.")).rstrip(" ?!."))
    for asks in _ASKS:
        found = asks.match(text)
        if found:
            name = found.group("s").strip(" ?!.,\"'")
            usable = 0 < len(name.split()) <= MAX_SUBJECT_WORDS and not _NOT_A_SUBJECT.search(name)
            return name if usable else ""
    return ""


def _medical(question: str) -> bool:
    """Sickness, injury and anything with a checked card stay with the medical books and the card."""
    return bool(fieldcare.about_sickness(question)) or fieldcare.find(question) is not None


def _norm(title: str) -> str:
    text = " ".join(re.sub(r"[^\w()]+", " ", title.casefold()).split())
    text = text.removeprefix("the ")
    return text[:-1] if len(text) > 4 and text.endswith("s") else text


def _by_title(kiwix: Kiwix, book: Book, name: str) -> list[str]:
    """The path of the article whose title is the subject itself."""
    wanted = _norm(name)
    for title, path in kiwix.suggest(book, name, CANDIDATES):
        if title[:1].isalnum() and _norm(title) == wanted and "(disambiguation)" not in title:
            return [path]
    return []


def _by_words(kiwix: Kiwix, book: Book, name: str) -> list[str]:
    """Full-text search, keeping only articles whose title has every word of the subject. Shortest title first."""
    terms = words(name)
    if not terms:
        return []
    _, items = kiwix.search_book(book, terms, CANDIDATES)
    good = [(title, link) for title, link, _ in items
            if "(" not in title and all(t.rstrip("s") in title.casefold() for t in terms)]
    good.sort(key=lambda item: len(item[0]))
    prefix = f"/content/{book.ident}/"
    return [link.removeprefix(prefix) for _, link in good[:MAX_ARTICLES] if link.startswith(prefix)]


def _article(page: str) -> tuple[str, list[str]]:
    """The article's title and its paragraphs, without tables and reference marks."""
    found = re.search(r"<title[^>]*>(.*?)</title>", page, re.DOTALL | re.IGNORECASE)
    title = " ".join(html.unescape(found.group(1)).split()) if found else ""
    body = re.sub(r"<(table|style|script|sup)\b.*?</\1\s*>", " ", page, flags=re.DOTALL | re.IGNORECASE)
    # A paragraph's links and italics must not split it into lines.
    paragraphs = (" ".join(plain(re.sub(r"</?(a|i|b|span|em|strong)\b[^>]{0,3000}>", "", p)).split())
                  for p in re.findall(r"<p\b[^>]*>(.*?)</p>", body, re.DOTALL | re.IGNORECASE))
    return title, [p for p in paragraphs if len(p) >= MIN_PARAGRAPH_CHARS]


def _opening(paragraphs: list[str]) -> tuple[str, int]:
    """The first paragraphs, up to LEAD_CHARS, and how many were used."""
    lead: list[str] = []
    size = 0
    for paragraph in paragraphs:
        if size >= LEAD_CHARS:
            break
        lead.append(paragraph)
        size += len(paragraph)
    return "\n".join(lead)[:LEAD_CHARS].rstrip(), len(lead)


def _is_a_list_of_meanings(lead: str) -> bool:
    """A page that only lists what the name can mean."""
    return bool(re.search(r"\b(may|commonly|can|most often|usually) (also )?refers? to\b", lead[:300]))


def _hits(kiwix: Kiwix, book: Book, path: str, rest: list[str]) -> list[dict[str, Any]]:
    link = f"/content/{book.ident}/{path}"
    title, paragraphs = _article(kiwix.page(link))
    lead, used = _opening(paragraphs)
    if not title or not lead or _is_a_list_of_meanings(lead):
        return []
    texts = [lead]
    pieces = passages("\n".join(paragraphs[used:]), EXTRA_CHARS) if rest else []
    best = max(pieces, key=lambda p: overlap(rest, p), default="")
    if best and overlap(rest, best) > 0:
        texts.append(best[:EXTRA_CHARS])
    return [{"rank": 0, "score": 1.0, "section": "title match", "source": book.title, "title": title,
             "path": link, "text": text} for text in texts]


def lookup(kiwix: Kiwix, question: str) -> list[dict[str, Any]]:
    """Passages from the article a general-knowledge question is about. Never fatal: [] when in doubt."""
    name = subject(question)
    if not name or _medical(question):
        return []
    try:
        book = next((b for b in kiwix.books() if b.name in BOOK_NAMES), None)
        if book is None:
            return []
        about = set(words(name))
        rest = [w for w in words(question) if w not in about]
        for path in _by_title(kiwix, book, name) or _by_words(kiwix, book, name):
            hits = _hits(kiwix, book, path, rest)
            if hits:
                return hits
    except (RuntimeError, ValueError) as exc:
        LOG.warning("the Wikipedia title lookup failed: %s", exc)
    return []
