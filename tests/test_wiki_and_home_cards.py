"""The Wikipedia title lookup, and the wound and canning cards. No real server is used."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from ember import (
    carecards,
    fevercards,
    fieldcare,
    homecards,
    huntcards,
    kb,
    kiwix,
    library,
    urgentcards,
    watercards,
    wikipedia,
)
from ember.kiwix import Kiwix

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ('<entry><name>wikipedia_en_all</name><title>Wikipedia</title><language>eng</language>'
           '<link href="/content/wikipedia_en_all_2026-02" type="text/html"/></entry>')
LEAD = "The <b>Battle of Hastings</b> was fought in 1066 between the Normans and the English." \
    '<sup class="reference">[1]</sup>'
ARTICLE = (f"<html><head><title>Battle of Hastings</title></head><table><p>{'infobox ' * 9}</p></table>"
           f"<p>{LEAD}</p><p>{'Background of the campaign. ' * 50}</p>"
           "<p>The Normans under William won the battle after a long day of fighting.</p></html>")


def _server(monkeypatch: pytest.MonkeyPatch, titles: list[tuple[str, str]], found: str = "") -> list[str]:
    asked: list[str] = []

    def fake(url: str, timeout: int, limit: int = 0) -> str:
        asked.append(url)
        if "/catalog/" in url:
            return CATALOG
        if "/suggest?" in url:
            return json.dumps([{"value": v, "path": p, "kind": "path"} for v, p in titles]
                              + [{"value": "x ", "kind": "pattern"}])
        if "/search?" in url:
            return found
        return ARTICLE

    monkeypatch.setattr(kiwix, "call_text", fake)
    return asked


@pytest.mark.parametrize(("ask", "name"), [
    ("When was the battle of Hastings and who won?", "battle of hastings"),
    ("How does a heat pump work?", "heat pump"), ("Who was Ada Lovelace?", "ada lovelace"),
    ("What's the Treaty of Westphalia?", "treaty of westphalia"), ("Can you tell me about the Beatles", "beatles"),
    ("Who invented the telephone?", "telephone"), ("When did the Titanic sink?", "titanic"),
    ("When was the Magna Carta signed?", "magna carta"), ("How do I fix my sink?", ""), ("What is my IP address?", ""),
    ("What is 5 + 5?", ""), ("What is the dose of amoxicillin?", ""), ("thanks", ""),
])
def test_only_general_questions_have_a_subject(ask: str, name: str) -> None:
    assert wikipedia.subject(ask) == name


def test_the_article_with_that_title_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _server(monkeypatch, [
        ("Battle of Hastings (album)", "Album"), ("Battle Of Hastings", "Battle_Of_Hastings")])
    hits = wikipedia.lookup(Kiwix("http://127.0.0.1:8090"), "When was the battle of Hastings and who won?")
    assert [h["title"] for h in hits] == ["Battle of Hastings", "Battle of Hastings"]
    assert hits[0]["text"].startswith("The Battle of Hastings was fought in 1066") and "[1]" not in hits[0]["text"]
    assert "infobox" not in hits[0]["text"] and "William won" in hits[1]["text"]
    assert all(len(h["text"]) <= wikipedia.LEAD_CHARS for h in hits)
    assert hits[0]["path"] == "/content/wikipedia_en_all_2026-02/Battle_Of_Hastings"
    assert not any("/search?" in url for url in asked)


def test_word_search_is_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    item = "<item><title>Battle of Hastings</title><link>/content/wikipedia_en_all_2026-02/Battle_of_Hastings" \
           "</link><description>d</description></item>"
    _server(monkeypatch, [], item)
    hits = wikipedia.lookup(Kiwix("http://127.0.0.1:8090"), "What was the hastings battle?")
    assert hits and hits[0]["title"] == "Battle of Hastings"


@pytest.mark.parametrize("ask", ["What is appendicitis?", "What is water purification?", "Explain my code"])
def test_medicine_and_cards_never_go_to_wikipedia(monkeypatch: pytest.MonkeyPatch, ask: str) -> None:
    asked = _server(monkeypatch, [])
    assert wikipedia.lookup(Kiwix("http://127.0.0.1:8090"), ask) == [] and asked == []


def test_a_broken_server_is_not_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*_a: Any) -> str:
        raise RuntimeError("down")

    monkeypatch.setattr(kiwix, "call_text", down)
    assert wikipedia.lookup(Kiwix("http://127.0.0.1:8090"), "Who was Ada Lovelace?") == []


def _title(question: str) -> str:
    card = fieldcare.find(question)
    return card.title if card else ""


@pytest.mark.parametrize(("ask", "title"), [
    ("How do I can green beans?", "canning green beans"), ("Can I water bath green beans?", "canning green beans"),
    ("how long do you pressure can green beans at 5000 feet", "canning green beans"),
    ("I want to can tomatoes", "canning tomatoes"), ("canning peaches in syrup", "canning peaches"),
    ("How do I can venison?", "canning safely"), ("water bath canning for beginners", "canning safely"),
    ("Can tomatoes grow in shade?", ""), ("Can green beans cause gas?", ""), ("Where is the trash can?", ""),
    ("How do I clean a dirty wound?", "cleaning a fresh wound"),
    ("I stepped on a rusty nail", "cleaning a fresh wound"),
    ("How do I clean an infected cut?", "infected wound"), ("How do I clean a deep cut?", "severe bleeding"),
    ("How do I clean a cut of meat?", ""), ("clorox in creek water", "making water safe"),
    ("is rain water safe to drink", "making water safe"),
    ("kid has the runs, what do I mix for them to drink", "dehydration from diarrhea or vomiting"),
    ("who holds the record for the most home runs", ""),
])
def test_casual_wording_brings_up_the_right_card(ask: str, title: str) -> None:
    assert _title(ask) == title


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:,\d{3})?(?:/\d+)?", text))


def test_every_number_on_a_new_card_is_in_a_quoted_line() -> None:
    sources = json.loads((ROOT / "docs" / "card-sources.json").read_text(encoding="utf-8"))
    snake = fieldcare.titled("snakebite")
    assert snake is not None
    cards = (*urgentcards.CARDS, *urgentcards.LAST, *homecards.CARDS, *carecards.HEALTH, *carecards.FOOD,
             *huntcards.CARDS, *watercards.CARDS, *fevercards.CARDS)
    assert set(sources) - {snake.title} == {card.title for card in cards}
    for card in cards:
        quoted = _numbers(" ".join(row["quote"] for row in sources[card.title]))
        spoken = " ".join(card.steps).replace("911", "").replace("9-1-1", "")  # the number to call, not an amount
        assert _numbers(spoken) - quoted == set(), card.title
        assert len(fieldcare.show(card)) < 3_200


def test_the_rehydration_card_keeps_six_teaspoons() -> None:
    card = fieldcare.find("how do I make rehydration drink")
    assert card is not None and "6 level teaspoons of sugar" in card.steps[0] and "WHO" in card.source


def _row(title: str, quote_start: str) -> list[str]:
    """The numbers in one quoted table row, after the words that name it."""
    sources = json.loads((ROOT / "docs" / "card-sources.json").read_text(encoding="utf-8"))
    quote = next(r["quote"] for r in sources[title] if r["quote"].startswith(quote_start))
    return re.findall(r"\d+", quote.removeprefix(quote_start))


def _card_text(title: str) -> str:
    return next(fieldcare.show(c) for c in homecards.CARDS if c.title == title)


def test_boiling_water_tables_keep_their_columns() -> None:
    bands = ("up to 1,000 ft", "1,001 to 3,000 ft", "3,001 to 6,000 ft", "above 6,000 ft")
    pints, quarts = _row("canning tomatoes", "Hot Pints 40 min"), _row("canning tomatoes", "Raw Quarts")
    for band, p, q in zip(bands, ["40", *pints], quarts, strict=True):
        assert f"{band}: pints {p}, quarts {q}" in _card_text("canning tomatoes")
    hot_p, hot_q = ["20", *_row("canning peaches", "Hot Pints 20 min")], _row("canning peaches", "Quarts 25")
    raw_p, raw_q = _row("canning peaches", "Raw Pints"), _row("canning peaches", "Quarts 30")
    for band, a, b, c, d in zip(bands, hot_p, raw_p, ["25", *hot_q], ["30", *raw_q], strict=True):
        assert f"{band}: pints {a} / {b}, quarts {c} / {d}" in _card_text("canning peaches")


@pytest.mark.parametrize(("title", "dial", "weighted"), [
    ("canning green beans", "Raw Quarts 25 11", "Raw Quarts 25 10"),
    ("canning tomatoes", "10 11", "10 10"),
])
def test_pressure_tables_keep_their_columns(title: str, dial: str, weighted: str) -> None:
    a, b, c, d = [dial.split()[-1], *_row(title, dial)]
    low, high = [weighted.split()[-1], *_row(title, weighted)]
    text = _card_text(title)
    assert f"Dial gauge: {a} lb up to 2,000 ft; {b} lb to 4,000 ft; {c} lb to 6,000 ft; {d} lb to 8,000 ft" in text
    assert f"Weighted gauge: {low} lb up to 1,000 ft; {high} lb above" in text


@pytest.mark.parametrize("lead", ["Mercury commonly refers to:", "Lock may refer to:"])
def test_a_page_of_meanings_is_not_an_answer(lead: str) -> None:
    assert wikipedia._is_a_list_of_meanings(lead)
    assert not wikipedia._is_a_list_of_meanings("A heat pump moves heat from a cold place to a warm one.")


def test_the_named_article_comes_first_in_a_search(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    other = {"score": 0.9, "payload": {"text": "Norman castles and the battle.", "article_title": "Castles"}}
    monkeypatch.setattr(kb, "call_json", lambda url, *_a: {"embedding": [1.0] * kb.NOMAD_VECTOR_SIZE}
                        if url.endswith("/api/embeddings") else {"result": [other]})
    wide = library.Library("http://127.0.0.1:11434", "http://127.0.0.1:6333", "http://127.0.0.1:8090", tmp_path, "c")
    monkeypatch.setattr(wide, "search", lambda *_a: [])
    _server(monkeypatch, [("Battle Of Hastings", "Battle_Of_Hastings")])
    nomad = kb.NomadKB("http://127.0.0.1:11434", "http://127.0.0.1:6333", wide)
    hits = nomad.search("What was the battle of Hastings?", 6)
    assert [h["title"] for h in hits] == ["Battle of Hastings", "Castles"] and hits[0]["rank"] == 1


@pytest.mark.parametrize("ask", [
    "How do I make a clean cut in drywall?", "how to get a clean cut on acrylic",
    "How do I cut a trench in hard dirt?", "Is there a place we can fish near here?",
    "what can grow where we can fish", "how do I clean my car after a cut", "flush the cooling system bite point",
    "clean up a gash in my car's paint", "how do I wash a shirt with a cut in it", "so I can corn the market",
    "do you think we can beans and rice tonight", "is it safe to swim in river water",
    "how do I clean the bite of a drill", "we can chicken out if it rains", "how do I rinse the cut flowers",
])
def test_everyday_wording_brings_up_no_card(ask: str) -> None:
    assert _title(ask) == ""


@pytest.mark.parametrize(("ask", "title"), [
    ("how do I clean a dog bite", "cleaning a fresh wound"), ("wash out my son's cut", "cleaning a fresh wound"),
    ("there is dirt in the wound", "cleaning a fresh wound"), ("the cut is dirty", "cleaning a fresh wound"),
    ("cleaning wounds without a doctor", "cleaning a fresh wound"), ("I need to can peaches", "canning peaches"),
    ("how can I can corn", "canning safely"), ("can you can peaches at home", "canning peaches"),
])
def test_real_questions_still_bring_up_the_card(ask: str, title: str) -> None:
    assert _title(ask) == title
