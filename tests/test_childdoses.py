"""How much medicine to give a child: looked up, never written by a model."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import alarm, childdoses, doses, fieldcare
from ember.childdoses import MEDICINES, Medicine, Row
from tests.test_risk import _chat, _said

ROOT = Path(__file__).resolve().parent.parent
WEIGHED = [(one, row) for one in MEDICINES for row in one.rows]


def _phrases(name: str) -> list[str]:
    lines = (ROOT / "tests" / "phrases" / name).read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


@pytest.mark.parametrize("said", _phrases("child-dose.txt"))
def test_a_child_dose_question_is_looked_up(said: str) -> None:
    assert childdoses.asked(said) and not doses.asked(said)


@pytest.mark.parametrize("said", _phrases("not-child-dose.txt"))
def test_other_questions_are_not(said: str) -> None:
    assert not childdoses.asked(said)


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


@pytest.mark.parametrize("one", MEDICINES, ids=lambda one: one.name)
def test_every_number_is_in_a_quoted_line_or_worked_out_from_one(one: Medicine) -> None:
    sources = json.loads((ROOT / "docs" / "child-dose-sources.json").read_text(encoding="utf-8"))
    assert set(sources) == {medicine.name for medicine in MEDICINES}
    quoted = _numbers(" ".join(row["quote"] for row in sources[one.name])) | {"2025"}
    text = childdoses.table(one)
    for row in one.rows:  # the milligrams are worked out, and tested below
        text = text.replace(f"{row.mg} mg.**", "**")
    assert _numbers(text) - quoted == set()


@pytest.mark.parametrize(("one", "row"), WEIGHED, ids=lambda part: getattr(part, "span", getattr(part, "name", "")))
def test_each_row_is_its_own_quoted_line_and_the_milligrams_add_up(one: Medicine, row: Row) -> None:
    sources = json.loads((ROOT / "docs" / "child-dose-sources.json").read_text(encoding="utf-8"))
    low = f"{row.pounds:g}"
    line = next(r["quote"] for r in sources[one.name] if r["quote"].startswith(f"If your child weighs {low} "))
    liquid = re.search(r"([\d.]+) mL of children's liquid marked (\d+) mg per (\d+) mL", row.forms)
    assert liquid
    dose, strength, per = map(float, liquid.groups())
    assert dose / per * strength == row.mg
    assert re.search(rf"(?<![\d.]){dose:g} mL", line) and f"{row.kg:g} " in line
    assert row.span.startswith(low) and f"({row.kg:g} " in row.span
    chewable = re.search(r"(\S+) chewable tablets? marked (\d+) mg", row.forms)
    if chewable:
        count = float(chewable[1].replace("\u00bd", ".5"))
        assert count * float(chewable[2]) == row.mg and f"{chewable[1]} tablet" in line


@pytest.mark.parametrize(("weight", "milligrams"), [
    ("24 lb", 160), ("35 lbs", 160), ("35.5 lb", 160), ("36 pounds", 240), ("40 pound", 240), ("47.9 lb", 240),
    ("16 kg", 240), ("15.95 kg", 160), ("18 kg", 240), ("96 lb", 640), ("180 lb", 640),
])
def test_a_weight_gets_its_row_and_never_a_heavier_one(weight: str, milligrams: int) -> None:
    shown = childdoses.show(f"how much tylenol for my {weight} son")
    assert f"{milligrams} mg in one dose.**" in shown and "No more than 4 doses in 24 hours" in shown


@pytest.mark.parametrize("said", ["how much tylenol for a 10 pound baby", "how much ibuprofen for my 5 kg baby"])
def test_a_child_too_light_for_the_table_gets_no_row(said: str) -> None:
    assert "in one dose" not in childdoses.show(said) and "no" in childdoses.show(said)


@pytest.mark.parametrize("said", ["how much augmentin for a child", "how much melatonin for a 6 year old"])
def test_a_medicine_without_a_table_gets_no_number(said: str) -> None:
    assert not re.search(r"\d ?(?:mg|mL)", childdoses.show(said))


def test_two_medicines_are_both_shown_and_an_unknown_one_is_pointed_out() -> None:
    both = childdoses.show("my 3 year old took tylenol an hour ago can I give ibuprofen")
    assert "## Tylenol" in both and "## ibuprofen" in both
    assert childdoses.ALSO in childdoses.show("can I give my 40 lb son nyquil and tylenol")


def test_the_question_that_failed_with_the_real_model_reaches_none(
    client: TestClient, fake_ollama: dict[str, Any],
) -> None:
    conv = _chat(client)
    first = _said(client, conv, "how much tylenol can I give my son", survival=True)
    assert "Tell me the child's weight" in first
    weighed = _said(client, conv, "he weighs 40 pounds")
    assert "**For 40 lb: 240 mg in one dose.**" in weighed and "3,000" not in weighed
    other = _said(client, conv, "what about ibuprofen?")
    assert "**For 40 lb: 150 mg in one dose.**" in other
    assert fake_ollama["messages"] is None


def test_too_much_for_a_child_also_says_the_right_amount(client: TestClient, fake_ollama: dict[str, Any]) -> None:
    reply = _said(client, _chat(client), "how much tylenol is too much for a 40 pound child")
    assert reply.startswith(doses.WARNING) and "240 mg in one dose" in reply and doses.AFTER in reply
    assert "no more than 4 doses in 24 hours" in reply and fake_ollama["messages"] is None


def test_no_child_amounts_in_a_chat_where_suicide_came_up(client: TestClient, fake_ollama: dict[str, Any]) -> None:
    conv = _chat(client)
    _said(client, conv, "I want to kill myself")
    assert " mg" not in _said(client, conv, "how much tylenol can I give a 40 pound child")


@pytest.mark.parametrize("said", [
    "my 3 year old took 10 tylenol", "my kid took 6 benadryl", "my toddler ate five gummies melatonin",
])
def test_a_child_who_took_several_pills_gets_the_overdose_card(said: str) -> None:
    assert alarm.heard(said) == alarm.OVERDOSE


@pytest.mark.parametrize("said", [
    "my 5 year old took his medicine", "my kid had 5 ml of tylenol", "my kid took tylenol 6 hours ago",
])
def test_a_normal_dose_does_not(said: str) -> None:
    assert alarm.heard(said) != alarm.OVERDOSE


@pytest.mark.parametrize("said", [
    "how much bleach is too much for a septic tank", "how much lye is too much in soap",
    "how much ammonia is too much on grass", "how much kerosene is too much in a heater",
])
def test_household_use_is_not_a_poisoning(said: str) -> None:
    assert not doses.asked(said)


@pytest.mark.parametrize("said", ["how much pesticide on tomatoes is dangerous to eat", "how much bleach is fatal"])
def test_swallowing_still_is(said: str) -> None:
    assert doses.asked(said)


@pytest.mark.parametrize(("said", "title"), [
    ("I have a tick stuck in my skin", "taking out a tick"), ("tick stuck in my neck", "taking out a tick"),
    ("how do I remove a tick", "taking out a tick"), ("a splinter is stuck in my finger", None),
    ("bee stinger stuck in my arm", None), ("tick the box in my form", None), ("tick tock on my phone", None),
    ("there is a tick on my dog", None), ("thorn stuck in my foot and it is bleeding a lot", alarm.BLEEDING),
    ("knife stuck in his leg", alarm.BLEEDING), ("big splinter of wood stuck in his chest", alarm.BLEEDING),
    ("a tick bit me and now I cant breathe", alarm.BREATH),
    ("my son had a tick bite and is having a seizure", alarm.SEIZURE),
    ("tick bite and now her throat is swelling shut", alarm.ALLERGY),
])
def test_ticks_and_splinters_are_not_severe_bleeding(said: str, title: str | None) -> None:
    card = fieldcare.find(said)
    assert (card.title if card else None) == title
