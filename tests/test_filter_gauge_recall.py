"""The water filter card, older messages found again, forum labels and readable book names."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from ember import fieldcare, kb, lanes, recall
from ember.db import init_db

POND = ("The power has been off for a few days, the water has stopped flowing from the taps. I have a pond I can get "
        "water from. I have some supplies and need to build a water filtration system so I have drinkable water for "
        "myself and my five family members and two cats. Tell me what I need to scrounge / collect to build this.")


@pytest.mark.parametrize("question", [
    POND, "is there a better filter I can make with items from around the house?", "how do I build a water filter",
    "make a sand and charcoal filter for creek water", "DIY bucket water filter",
    "how does a biosand filter go together",
])
def test_building_a_filter_gets_its_own_card(question: str) -> None:
    card = fieldcare.find(question)
    assert card is not None and card.title == "building a water filter", question
    text = fieldcare.card_text(card.title, question)
    assert text.index("not safe to drink yet") < text.index("4 inches of gravel") < text.index("always boil or bleach")
    assert not lanes.urgent(question)


@pytest.mark.parametrize(("question", "title"), [
    ("how much bleach for a gallon of water", "making water safe"), ("is pond water safe to drink",
    "making water safe"),
    ("how do I make a coffee filter", None), ("build a low pass filter for a water pump sensor", None),
    ("how do I change the water filter on my fridge", None), ("make a python script to filter water readings", None),
])
def test_other_filters_do_not(question: str, title: str | None) -> None:
    card = fieldcare.find(question)
    assert (card.title if card else None) == title


# ---------- older messages ----------
def _long_chat(tmp_path: Any, upto: int) -> sqlite3.Connection:
    path = tmp_path / "e.db"
    init_db(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("INSERT INTO users(id, username, pw_hash, is_admin, created_at) VALUES (1, 'u', 'x', 0, 0)")
    conn.execute("INSERT INTO conversations(id, user_id, title, model, kb, created_at, updated_at, "
                 "summary, summary_upto)"
                 " VALUES (1, 1, 't', 'm', 'none', 0, 0, 'They talked.', ?)", (upto,))
    said = [("user", "The generator is a Honda EU2200 and its spark plug gap is 0.028 inch."),
            ("assistant", "Noted. Set the gap with a feeler gauge."), ("user", "What about beans?"),
            ("assistant", "Soak them overnight."), ("user", "what was the spark plug gap on the generator?")]
    for n, (role, text) in enumerate(said, 1):
        conn.execute("INSERT INTO messages(id, conversation_id, role, content, thinking, sources, model, created_at) "
                     "VALUES (?, 1, ?, ?, '', '[]', 'm', 0)", (n, role, text))
    return conn


def test_an_older_message_is_found_again(tmp_path: Any) -> None:
    conn = _long_chat(tmp_path, 4)
    found = recall.older(conn, 1, "what was the spark plug gap on the generator?", 2_000)
    assert found.startswith(recall.HEAD) and "0.028 inch" in found and "beans" not in found
    assert recall.older(conn, 1, "what was the spark plug gap on the generator?", 20) == ""  # no room
    assert recall.older(conn, 1, "thanks", 2_000) == "" and recall.older(conn, 1, "solar panel tilt angle", 2_000) == ""
    conn.close()


def test_nothing_is_added_while_the_whole_chat_still_fits(tmp_path: Any) -> None:
    conn = _long_chat(tmp_path, 0)
    assert recall.older(conn, 1, "what was the spark plug gap on the generator?", 2_000) == ""
    conn.close()


# ---------- sources ----------
@pytest.mark.parametrize(("name", "title"), [
    ("zimgit-post-disaster_-_deer_hunt_basics_Hunting_Trapping__4_.pdf-9d973a3be643.pdf", "deer hunt basics"),
    ("zimgit-post-disaster_-_whitetail-deer-hunting_Hunting_Trapping__13_.pdf-e2cf610f6237.pdf",
    "whitetail deer hunting"),
    ("TC_3-22.9_Rifle_and_Carbine.pdf-b2f6e3bb9edc.pdf", "TC 3-22.9 Rifle and Carbine"),
    ("7dayplan.pdf-ae78969e0bbf.pdf", "7dayplan"),
])
def test_an_uploaded_book_has_a_readable_name(name: str, title: str) -> None:
    assert kb._file_title(name) == title
    hit = kb._snippet({"score": 0.8, "payload": {"source": f"/app/storage/kb_uploads/{name}", "text": "x"}})
    assert hit["title"] == hit["source"] == title and hit["file"] == name


def test_a_forum_post_is_marked_for_the_model() -> None:
    hit = {"rank": 1, "source": "Cooking Q&A", "title": "Crackling", "text": "Dry the skin.", "forum": True}
    assert "[1] Cooking Q&A (forum post) — Crackling" in kb.format_context([hit])
    assert "(forum post)" not in kb.format_context([{**hit, "forum": False}])
    assert kb._FORUM.search("outdoors.stackexchange.com_en_all.zim") and not kb._FORUM.search("Wikipedia Saw")
