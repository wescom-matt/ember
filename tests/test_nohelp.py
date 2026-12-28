"""Ember is for when nobody is coming: whatever sends you for help also says what to do without it."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ember import alarm, emergency, fieldcare, nohelp
from ember.prompts import PLAIN_PROMPT

from .conftest import ADMIN_PW, login

ROOT = Path(__file__).resolve().parent.parent
_HELP = re.compile(r"\b(?:911|988|1-800-222-1222|doctor|medic|hospital|ambulance)\b", re.IGNORECASE)


def test_every_card_that_names_help_says_what_to_do_without_it() -> None:
    for card in fieldcare._every_card():
        if card.kind in ("Shop card", "Kitchen card"):
            continue
        if _HELP.search(" ".join(card.steps)):
            assert nohelp.steps(card.title), card.title


def test_the_steps_belong_to_real_cards_and_show_in_the_chat() -> None:
    for title, steps in nohelp.STEPS.items():
        card = fieldcare.titled(title)
        assert card is not None, title
        text = fieldcare.show(card)
        assert all(step in text for step in steps), title
        assert card.gentle or f"**{nohelp.HEAD}**" in text, title
        assert len(text) < 5_600, title


def test_no_card_opens_by_sending_you_to_a_phone() -> None:
    for title in nohelp.STEPS:
        card = fieldcare.titled(title)
        assert card is not None and not card.steps[0].startswith(("Call", "Get help", "**Call")), title


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:,\d{3})?(?:/\d+)?", text))


def test_every_number_is_in_a_quoted_line() -> None:
    sources = json.loads((ROOT / "docs" / "nohelp-sources.json").read_text(encoding="utf-8"))
    assert set(sources) == set(nohelp.STEPS)
    for title, steps in nohelp.STEPS.items():
        quoted = _numbers(" ".join(row["quote"] for row in sources[title]))
        spelled = {"1", "7"} if title == alarm.SNAKE else set()  # the book writes "one to seven hours"
        assert _numbers(" ".join(steps).replace("988", "")) - quoted - spelled == set(), title


@pytest.mark.parametrize("title", [alarm.POISON, alarm.OVERDOSE])
def test_nothing_makes_them_throw_up_and_charcoal_is_only_for_the_awake(title: str) -> None:
    text = " ".join(nohelp.steps(title))
    assert not re.search(r"make (?:them|him|her) (?:throw up|vomit)|salt(?:y)? water", text)
    assert all("wide awake" in step for step in nohelp.steps(title) if "activated charcoal" in step)


def test_poisoning_is_nothing_by_mouth_with_a_named_list_of_exceptions() -> None:
    card = fieldcare.titled(alarm.POISON)
    assert card is not None and "nothing by mouth" in card.steps[0]
    first, second, *rest = nohelp.steps(alarm.POISON)
    assert first.startswith("**Nothing by mouth, and no charcoal.**") and "no charcoal" in first
    assert "only for these" in second and "wide awake and swallow well" in second and "no water and no milk" in second
    assert not any("water or milk" in step for step in (*card.steps, *rest))


def test_charcoal_is_given_on_the_pills_card_and_nowhere_else() -> None:
    giving = [title for title, steps in nohelp.STEPS.items() if any("give activated charcoal" in s for s in steps)]
    assert giving == [alarm.OVERDOSE]
    pills = " ".join(nohelp.steps(alarm.OVERDOSE))
    assert "**No charcoal** if they are drowsy" in pills and "iron pills or lithium" in pills


def test_only_a_coral_snake_bite_goes_below_the_heart() -> None:
    card = fieldcare.titled(alarm.SNAKE)
    assert card is not None
    for text in (" ".join(card.steps), " ".join(nohelp.steps(alarm.SNAKE))):
        assert "at about heart level" in text
        assert re.search(r"\*\*Coral snake:\*\*(?: keep it)? below the heart\.", text)
        assert text.count("below the heart") == 1


def test_the_emergency_screen_and_the_saved_page_have_them() -> None:
    cards = {n["card"]["title"]: n["card"] for n in emergency.flow()["nodes"].values() if "card" in n}
    page = emergency.saved_page()
    for title, card in cards.items():
        assert card["alone"] == list(nohelp.steps(title))
    assert page.count(nohelp.HEAD + "</h3>") == sum(bool(c["alone"]) for c in cards.values())


def test_the_model_is_told_that_nobody_is_coming() -> None:
    assert "cannot be reached" in PLAIN_PROMPT and "without it" in PLAIN_PROMPT
    note = fieldcare.guidance("my son has a fever", "", None) or ""
    assert "when none can be reached" in " ".join(note.split())


def test_despair_gets_a_person_when_the_line_is_dead() -> None:
    card = fieldcare.titled(alarm.SUPPORT)
    assert card is not None
    text = fieldcare.show(card)
    assert "closest person you trust" in card.steps[1] and card.steps[-1].endswith("What is happening right now?")
    assert not any("988" in step or "911" in step for step in (*card.steps, *nohelp.steps(alarm.SUPPORT)))
    assert "If phones work" in text.strip().splitlines()[-1] and "988" in card.note
    assert "closest person you trust" in fieldcare.STAY and "If phones work" in fieldcare.STAY


@pytest.mark.parametrize("commands", [False, True])
def test_the_poison_list_does_not_set_off_the_mixing_warning(client: TestClient, commands: bool) -> None:
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"model": "", "kb": "nomad"}).json()["id"]
    ask = {"content": "my son ate wild mushrooms", "model": "qwen3.5-9b-4k", "kb": "nomad", "exec": commands}
    assert client.post(f"/api/conversations/{conv}/messages", json=ask).status_code == 200
    saved = client.get(f"/api/conversations/{conv}").json()["messages"][-1]["content"]
    assert alarm.POISON in saved and "bleach, lye" in saved and "Never mix" not in saved
