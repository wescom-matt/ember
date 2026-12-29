"""Emergencies typed in few words or broken English, such as "wife she bleed much no stop what do"."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from ember import alarm, fieldcare, plainwords

PHRASES = Path(__file__).resolve().parent / "phrases"


def _lines(name: str) -> list[str]:
    return [line for line in (PHRASES / name).read_text(encoding="utf-8").splitlines() if line.strip()]


def _wrong(name: str) -> list[tuple[str, str, str | None]]:
    """What each phrase should bring up and what it did. No title means the emergency button without a card."""
    wrong = []
    for line in _lines(name):
        said, _, title = line.partition("\t")
        found = fieldcare.find(said)
        got = found.title if found else alarm.heard(said)
        if got != title:
            wrong.append((said, title, got))
    return wrong


def test_broken_english_brings_up_the_right_card() -> None:
    assert _wrong("plain.txt") == []


def test_phrases_the_rules_were_not_written_for() -> None:
    """Never add a rule for a line in this file: it shows how Ember does on words it has not met."""
    wrong = _wrong("plain-unseen.txt")
    assert len(wrong) <= 0.35 * len(_lines("plain-unseen.txt")), wrong


def test_everyday_talk_in_broken_english_brings_up_nothing() -> None:
    assert [said for said in _lines("plain-calm.txt") if plainwords.card(alarm.flat(said))] == []


def test_the_everyday_lists_stay_quiet_too() -> None:
    known = {"How do I know if someone's choking", "omg i cut my finger again lol"}  # the older rules
    everyday = [said for name in ("calm.txt", "calm-feelings.txt", "calm-written.txt") for said in _lines(name)]
    assert [said for said in everyday if alarm.heard(said) and said not in known] == []


def test_despair_is_left_to_its_own_rules() -> None:
    for said in [*_lines("despair.txt"), *_lines("despair-written.txt")]:
        if alarm.crisis(said):
            assert alarm.heard(said) == alarm.SUPPORT
    assert plainwords.card("i want take all my pill") == ""
    assert plainwords.card("i want kill me") == ""


@pytest.mark.parametrize(("said", "title"), [
    ("hot water fell on my baby", alarm.BURN),
    ("boiling oil fell on him", alarm.BURN),
    ("a tree fell on him", alarm.HEAD),
    ("I can't breath", alarm.BREATH),
    ("he is not breathing", alarm.CPR),
    ("the baby has something in his throat", alarm.CHOKING_BABY),
    ("my heart is stopping", alarm.HEART),
])
def test_cards_that_are_easy_to_mix_up(said: str, title: str) -> None:
    found = fieldcare.find(said)
    assert found is not None and found.title == title


def test_the_dog_is_not_a_person() -> None:
    assert plainwords.card("my dog no wake") == ""
    assert plainwords.card("dog bite my child much blood") == "BLEEDING"


def test_every_card_it_names_exists() -> None:
    for name, _ in plainwords._RULES:
        assert name in alarm._BY_NAME
    assert all(fieldcare.titled(title) for title in alarm._BY_NAME.values())


def test_a_long_message_does_not_hold_it_up() -> None:
    for word in ("he ", "blood ", "my son fall ", "cold he sun ", "face of my mother "):
        began = time.perf_counter()
        plainwords.card(alarm.flat(word * alarm.MAX_CHARS))
        assert time.perf_counter() - began < 1
