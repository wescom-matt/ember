"""Field cards: they show for real emergencies, stay away from everything else, and keep their numbers."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ember import fieldcare


@pytest.mark.parametrize(("question", "title"), [
    ("Off grid, no doctor. A deep cut on the forearm is spurting blood. What do I do?", "severe bleeding"),
    ("How do I put on a tourniquet?", "severe bleeding"),
    ("the bleeding won't stop", "severe bleeding"),
    ("A child with diarrhea is getting dehydrated. How do I make rehydration drink?", "dehydration from diarrhea"),
    ("How do I treat a second degree burn on the hand?", "burns"),
    ("I burned my hand on the stove", "burns"),
    ("A wound is red, hot, swollen, and has a red streak going up the arm.", "infected wound"),
    ("I have a tooth abscess and no dentist for months", "tooth abscess"),
    ("A rattlesnake bit my leg", "snakebite"),
    ("what to do for a snake bite", "snakebite"),
    ("Someone working in the heat is confused, hot and has stopped sweating", "heat stroke"),
    ("How do I splint a broken forearm?", "broken bone"),
    ("I think my wrist is broken", "broken bone"),
    ("How much bleach do I add to a gallon of water to make it safe?", "making water safe"),
    ("how do I purify creek water", "making water safe"),
    ("he fell in the lake and has hypothermia", "hypothermia"),
    ("stung by a bee and his throat is closing", "severe allergic reaction"),
    ("she is not breathing", "not breathing"),
])
def test_an_emergency_gets_its_card(question: str, title: str) -> None:
    card = fieldcare.find(question)
    assert card is not None and card.title.startswith(title)


@pytest.mark.parametrize("question", [
    "How do I bleed the brakes on a 2013 Murano?", "How do I burn an ISO to a CD?",
    "How do I burn firmware to an ESP32?",
    "My tomato plants have an infection on the leaves", "How do I dehydrate fruit without a dehydrator?",
    "How do I snake a drain?", "How do I fix a broken link in my code?", "What gauge wire for 40 amps?",
    "How do I solder copper pipe at the right temperature?", "How do I replace the water pump on a Ford F-150?",
    "How much chlorine for a 10,000 gallon pool of water to be safe?", "Is my laptop infected with malware?",
    "Write a constitution for a small community",
    "A trace burned on the circuit board", "The heat sink on my amplifier is hot", "How do I boil potatoes?",
    "Check disk usage", "How do I grow potatoes from seed potatoes?", "", "ok",
])
def test_other_questions_do_not(question: str) -> None:
    assert fieldcare.find(question) is None


def test_the_numbers_that_matter() -> None:
    text = {c.title: fieldcare.show(c) for c in fieldcare.CARDS}
    water = text["making water safe"]
    assert "8 drops if the label says 6%" in water and "6 drops if it says 8.25%" in water and "30 minutes" in water
    drink = text["dehydration from diarrhea or vomiting"]
    assert "6 level teaspoons of sugar and half a level teaspoon of salt" in drink and "1 liter" in drink
    assert "not raised high" in text["snakebite"] and "Do not cut it" in text["snakebite"]
    assert "no tight band and no wrap" in text["snakebite"]
    assert "2 to 4 inches above the wound" in text["severe bleeding"]
    assert "0.3 mg for an adult" in text["severe allergic reaction"]


def test_help_is_mentioned_once_on_a_card() -> None:
    for card in fieldcare.CARDS:
        shown = fieldcare.show(card)
        assert shown.count(fieldcare.HELP) == 1 and "see a doctor" not in shown.lower()


def test_a_card_is_shown_once_in_a_chat() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, conversation_id, role, content)")
    first = fieldcare.lead(conn, 1, "a snake bit me")
    assert first.startswith("**Field card: snakebite**")
    conn.execute("INSERT INTO messages(conversation_id, role, content) VALUES (1, 'assistant', ?)", (first + "More.",))
    assert fieldcare.lead(conn, 1, "the snake bit me an hour ago") == ""
    assert fieldcare.lead(conn, 2, "a snake bit me") == first


def test_the_model_is_told_how_to_use_the_card() -> None:
    card = fieldcare.find("a snake bit me")
    assert card is not None
    note = fieldcare.guidance("a snake bit me", fieldcare.show(card), "PASSAGES") or ""
    assert note.startswith("PASSAGES") and "do not repeat it or contradict it" in note
    general = fieldcare.guidance("how do I treat a fever in a child", "", None) or ""
    assert "Never refuse" in general and "Say it once" in general
    assert fieldcare.guidance("how do I solder", "", "PASSAGES") == "PASSAGES"
    assert fieldcare.guidance("my chickens have worms", "", None) is None


@pytest.mark.parametrize(("question", "title"), [
    ("How do I replace the water pump on a 2013 Nissan Murano? It's inside the engine.", "water pump on the Nissan"),
    ("How do I spot and fix a cold solder joint?", "soldering"),
    ("What iron temperature should I use for leaded and for lead-free solder, and which flux?", "soldering"),
])
def test_shop_cards(question: str, title: str) -> None:
    card = fieldcare.find(question)
    assert card is not None and card.title.startswith(title)
    shown = fieldcare.show(card)
    assert shown.startswith("**Shop card: ") and fieldcare.HELP not in shown
    note = fieldcare.guidance(question, shown, None) or ""
    assert "do not add numbers of your own" in note and "medical" not in note


def test_the_nissan_card_says_chain_and_where_to_get_the_torques() -> None:
    card = fieldcare.find("Nissan Murano water pump")
    assert card is not None
    assert "timing chain, not a belt" in card.steps[0] and "service manual" in card.note


def _chat(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, conversation_id INT, role TEXT, content TEXT)")
    return conn


def _say(conn: sqlite3.Connection, text: str) -> None:
    conn.execute("INSERT INTO messages(conversation_id, role, content) VALUES (1, 'assistant', ?)", (text,))


def test_a_follow_up_keeps_to_the_card_shown_earlier(tmp_path: Path) -> None:
    conn = _chat(tmp_path)
    ask = "What if the water still smells odd?"
    assert fieldcare.seen(conn, 1, ask) == ""
    _say(conn, fieldcare.lead(conn, 1, "How much bleach makes a gallon of water safe to drink?"))
    shown = fieldcare.seen(conn, 1, ask)
    assert "8 drops" in shown and fieldcare.seen(conn, 2, ask) == ""
    note = fieldcare.guidance(ask, fieldcare.UNCHECKED, "passages", shown) or ""
    assert note.startswith("passages") and "never change them" in note and "8 drops" in note
    assert fieldcare.seen(conn, 1, "Write a Python script that sorts battery voltages by date please") == ""


@pytest.mark.parametrize(("first", "then", "answer"), [
    ("How much bleach do I add to a gallon of water?", "The label has no strength. How much for 5 gallons?",
     "40 drops"),
    ("My child has diarrhea. How do I make rehydration drink?", "She throws it up and I only have honey",
     "Never give honey"),
    ("A deep cut on the arm is spurting blood", "The tourniquet has been on for 3 hours and it hurts", "2 to 6 hours"),
    ("How do I replace the water pump on a 2013 Nissan Murano?", "What torque do the bolts need?", "is a guess"),
])
def test_likely_follow_ups_get_a_checked_answer_once(tmp_path: Path, first: str, then: str, answer: str) -> None:
    conn = _chat(tmp_path)
    _say(conn, fieldcare.lead(conn, 1, first))
    reply = fieldcare.lead(conn, 1, then)
    assert reply.startswith(f"**{fieldcare.CHECKED}") and answer in reply
    _say(conn, reply)
    assert fieldcare.lead(conn, 1, then) == "" and fieldcare.seen(conn, 1, then)


def test_a_first_question_can_bring_its_own_extra(tmp_path: Path) -> None:
    text = fieldcare.lead(_chat(tmp_path), 1, "How much bleach do I add to 5 gallons of water?")
    assert text.startswith("**Field card") and "40 drops" in text


@pytest.mark.parametrize(("ask", "title"), [
    ("My 12V switching power supply is dead. Walk me through repairing it.", "dead switching power supply"),
    ("How do I remove a through-hole chip without a desoldering gun and not lift the pads?",
     "removing a through-hole chip"),
    ("How do I remove an IC from the board?", "removing a through-hole chip"),
])
def test_more_shop_cards(ask: str, title: str) -> None:
    card = fieldcare.find(ask)
    assert card is not None and card.title == title


@pytest.mark.parametrize("ask", ["How do I remove a wood chip from my eye?",
 "What power supply does a Raspberry Pi 5 need?"])
def test_shop_cards_stay_out_of_other_questions(ask: str) -> None:
    card = fieldcare.find(ask)
    assert card is None or card.kind != "Shop card"


def test_shorted_capacitor_card() -> None:
    card = fieldcare.find("A circuit board is dead and I suspect a shorted capacitor. How do I find it?")
    assert card is not None and card.kind == "Shop card" and "not the beeper" in " ".join(card.steps)
    assert fieldcare.find("What size capacitor does a 12 V fan need?") is None
