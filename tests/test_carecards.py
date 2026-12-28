"""The cards for eyes, vomiting blood, diabetes, violence at home and storing food."""

from __future__ import annotations

import pytest

from ember import alarm, carecards, emergency, fieldcare, nohelp

DRY, FRESH = "storing dry and canned food", "keeping vegetables and fruit over winter"


@pytest.mark.parametrize(("asked", "title"), [
    ("she got bleach in her eyes", alarm.EYE), ("metal shavings in his eye", alarm.EYE),
    ("he got hit in the eye with a branch", alarm.EYE), ("my son is vomiting blood", alarm.BLOOD),
    ("he threw up something like coffee grounds", alarm.BLOOD), ("his blood sugar is 45", alarm.SUGAR),
    ("my diabetic husband is shaking and sweating", alarm.SUGAR), ("we ran out of insulin", alarm.SUGAR),
    ("my husband hits me", alarm.HOME), ("my boyfriend choked me", alarm.HOME),
    ("I'm scared of my dad", alarm.HOME), ("how do I store rice", DRY), ("weevils in my flour", DRY),
    ("the power is out, is the food in my fridge ok", DRY), ("how long do potatoes last in a root cellar", FRESH),
])
def test_plain_words_find_the_card(asked: str, title: str) -> None:
    card = fieldcare.find(asked)
    assert card is not None and card.title == title


@pytest.mark.parametrize("asked", [
    "keep an eye on the soup", "my dog is vomiting blood", "low sugar jam recipe", "my brother beats me at chess",
    "how do I store data in python", "what foods should a diabetic eat", "there is sand in the gas tank",
    "my husband hit his head", "how to can potatoes", "how do I install eye bolts in wood",
])
def test_other_questions_do_not(asked: str) -> None:
    card = fieldcare.find(asked)
    assert card is None or card not in (*carecards.HEALTH, *carecards.FOOD)


def test_the_emergency_screen_leads_to_them() -> None:
    cards = {n["card"]["title"]: n["card"] for n in emergency.flow()["nodes"].values() if "card" in n}
    for title in (alarm.EYE, alarm.BLOOD, alarm.SUGAR, alarm.HOME):
        assert cards[title]["alone"] == list(nohelp.steps(title)) != []


def test_nothing_by_mouth_when_they_cannot_swallow() -> None:
    sugar, blood = fieldcare.titled(alarm.SUGAR), fieldcare.titled(alarm.BLOOD)
    assert sugar is not None and "no food or drink" in sugar.steps[4] and "able to swallow" in sugar.steps[2]
    assert blood is not None and blood.steps[2].startswith("Nothing to eat or drink")
