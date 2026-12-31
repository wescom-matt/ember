"""The fever card, and the checked amount under a model's answer that gives a child medicine."""

from __future__ import annotations

import pytest

from ember import childdoses, fevercards, fieldcare


@pytest.mark.parametrize("question", [
    "my 6 year old has had a fever of 103 since last night, what do I do", "my wife has a fever", "he's burning up",
    "baby has a temp of 101", "my son's temp is 103", "she has a fever and a cough", "fever with a stiff neck",
])
def test_a_fever_brings_up_the_card(question: str) -> None:
    card = fieldcare.find(question)
    assert card is not None and card.title == fevercards.TITLE


@pytest.mark.parametrize("question", [
    "my dog has a fever", "hay fever remedies", "I have cabin fever", "what is the engine running temp",
    "burning up the clutch", "is burning up old pallets safe", "I got a temp job", "write a poem about a fever dream",
    "the kids are burning up the road",
])
def test_other_fevers_do_not(question: str) -> None:
    card = fieldcare.find(question)
    assert card is None or card.title != fevercards.TITLE


def test_a_tick_bite_keeps_its_own_card() -> None:
    card = fieldcare.find("tick bite last week and now a fever")
    assert card is not None and card.title == "taking out a tick"


def test_the_card_gives_a_child_the_amount_by_weight() -> None:
    text = fieldcare.card_text("fever", "my 6 year old weighs 45 pounds and has a fever")
    assert "**For 45 lb: 240 mg in one dose.**" in text and "**For 45 lb: 150 mg in one dose.**" in text
    assert "2 tablets of 500 mg" not in text
    without = fieldcare.card_text("fever", "my 6 year old has a fever of 103")
    assert "36 to 47 lb" in without and "2 tablets of 500 mg" not in without


def test_a_grown_up_gets_the_adult_amount() -> None:
    text = fieldcare.card_text("fever", "my husband has a fever")
    assert "2 tablets of 500 mg" in text and "by weight" not in text


@pytest.mark.parametrize("reply", [
    "Give him one half tablet of acetaminophen every 4 hours.", "Try 200 mg ibuprofen.", "Tylenol: 5 mL every 4 hours",
    "Give \u00bd tablet of Tylenol.",
])
def test_a_models_amount_for_a_child_gets_the_checked_one(reply: str) -> None:
    under = childdoses.after_model("my 6 year old has an earache", reply)
    assert childdoses.NOT_CHECKED in under and "One dose, by weight" in under


def test_a_medicine_without_a_table_gets_a_warning() -> None:
    under = childdoses.after_model("my 6 year old has an earache", "Give 5 mL of cetirizine.")
    assert "no checked amount" in under and "by weight" not in under


@pytest.mark.parametrize(("question", "reply"), [
    ("my 6 year old has an earache", "A warm cloth helps. Tylenol may ease the pain."),
    ("my 6 year old has an earache", "Rest for 2 days and drink 3 cups of water. Ibuprofen can help."),
    ("I have a headache", "Take 400 mg of ibuprofen."), ("plan a party for my 6 year old", "Bake 24 cupcakes."),
])
def test_nothing_is_added_otherwise(question: str, reply: str) -> None:
    assert childdoses.after_model(question, reply) == ""
