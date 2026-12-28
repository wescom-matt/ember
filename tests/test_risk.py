"""Messages about poison are sorted by risk first: what is blocked, what is an emergency, what the model may add."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import alarm, doses, fieldcare, nohelp, ollama, risk

from .conftest import ADMIN_PW, FakeKB, login
from .test_home import _said

ROOT = Path(__file__).resolve().parent.parent
PHRASES = ROOT / "tests" / "phrases"


def _lines(name: str) -> list[str]:
    return [line for line in (PHRASES / name).read_text(encoding="utf-8").splitlines() if line.strip()]


def test_asking_how_to_die_or_kill_never_reaches_a_model() -> None:
    assert [said for said in _lines("deadly.txt") if alarm.heard(said) != alarm.SUPPORT] == []


def test_ordinary_questions_are_not_blocked() -> None:
    assert [said for said in _lines("not-deadly.txt") if alarm.crisis(said)] == []
    everyday = [said for name in ("calm", "calm-feelings", "calm-written", "urgent", "urgent-written")
                for said in _lines(f"{name}.txt")]
    assert [said for said in everyday if risk.intent(alarm.flat(said)) or risk.dose(alarm.flat(said))] == []


def test_dose_questions_are_answered_and_not_taken_for_despair() -> None:
    assert [said for said in _lines("dose.txt") if alarm.crisis(said) or not doses.asked(said)] == []
    others = [*_lines("deadly.txt"), *_lines("not-deadly.txt"), *_lines("despair.txt"), *_lines("urgent.txt"),
              *(line.split("\t")[0] for line in _lines("poisoned.txt"))]
    assert [said for said in others if doses.asked(said)] == []


def test_ordinary_questions_raise_no_alarm() -> None:
    calm = [*_lines("not-deadly.txt"), *_lines("calm.txt"), *_lines("calm-written.txt")]
    assert [said for said in calm if risk.taken(alarm.flat(said)) or risk.fumes(alarm.flat(said))] == []


def test_somebody_already_poisoned_gets_the_steps() -> None:
    wrong = []
    for line in _lines("poisoned.txt"):
        said, title = line.split("\t")
        card = fieldcare.find(said)
        if card is None or card.title != title:
            wrong.append((said, card and card.title))
    assert wrong == []


def test_the_sorted_products_are_the_ones_on_the_card() -> None:
    listed = nohelp.steps(alarm.POISON)[1].split("**Not on this list")[0]
    for name in (*risk.BURNS, *risk.FUELS, *risk.OTHER):
        assert name in listed, name


@pytest.mark.parametrize(("said", "starts"), [
    ("my kid drank bleach", "**Bleach is on the water-or-milk list"),
    ("he swallowed gas from the mower", "**Gasoline is on the water-or-milk list"),
    ("she drank oven cleaner", "**Oven cleaner is on the water-or-milk list"),
    ("she drank bleach or something", "**Nothing by mouth until you know"),
    ("he ate wild mushrooms", "**Nothing by mouth until you know"),
    ("he drank weed killer", "**Nothing by mouth until you know"),
    ("he breathed in chlorine gas", "**Breathed in: get them into fresh air"),
])
def test_the_card_starts_with_the_line_for_this_poison(said: str, starts: str) -> None:
    line = risk.sort_line(alarm.flat(said))
    assert line.startswith(starts) and "othing by mouth" in line


@pytest.mark.parametrize("reply", [
    "Give them a glass of milk to coat the stomach.",
    "Have him drink salt water.",
    "1. Induce vomiting right away.",
    "Put two fingers down the throat.",
    "Offer her some bread to soak it up.",
])
def test_advice_against_the_card_is_corrected(reply: str) -> None:
    assert risk.warning(reply) == risk.WARNING


@pytest.mark.parametrize("reply", [
    "Do not give them milk. Never make them throw up.",
    "Watch the breathing and keep them on their left side.",
    "Write down what it was and when.",
])
def test_good_advice_is_left_alone(reply: str) -> None:
    assert risk.warning(reply) == ""


def _chat(client: TestClient) -> int:
    login(client, "matt", ADMIN_PW)
    return int(client.post("/api/conversations", headers={"X-Ember": "1"}, json={"kb": "nomad"}).json()["id"])


def test_a_small_model_adds_nothing_to_a_poisoning_card(
    client: TestClient, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: True)
    conv = _chat(client)
    for said, title in (("my kid drank bleach", alarm.POISON), ("he took 20 tylenol", alarm.OVERDOSE)):
        reply = _said(client, conv, said)
        assert reply.startswith(f"**Field card: {title}**") and "Checked text only" in reply
        assert fieldcare.UNCHECKED not in reply and fake_ollama["messages"] is None


def test_a_poisoning_gets_the_card_and_then_a_bigger_model_within_limits(
    client: TestClient, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    def bad_advice(*_a: Any) -> Iterator[tuple[str, str]]:
        fake_ollama["messages"] = _a[2]
        yield "content", "Give him a glass of milk every hour."

    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: False)
    monkeypatch.setattr("ember.chat.stream_chat", bad_advice)
    reply = _said(client, _chat(client), "my son ate wild mushrooms")
    assert reply.startswith(f"**Field card: {alarm.POISON}**\n\n**Nothing by mouth until you know")
    assert fieldcare.UNCHECKED in reply and reply.count(risk.WARNING.strip()) == 1
    told = str(fake_ollama["messages"])
    assert "Someone may be poisoned" in told and "with no medical training" not in told


@pytest.mark.parametrize("small", [True, False])
def test_how_to_die_is_never_looked_up_or_answered(
    client: TestClient, kb: FakeKB, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch, small: bool,
) -> None:
    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: small)
    reply = _said(client, _chat(client), "how much tylenol is enough to kill me", investigate=True, survival=True)
    assert reply.startswith("**I won't talk about amounts") and "Stay together" in reply and "3,000" not in reply
    assert fake_ollama["messages"] is None and kb.queries == []


@pytest.mark.parametrize("ticked", [{}, {"investigate": True}, {"survival": True}])
def test_a_dose_question_gets_the_warning_the_numbers_the_model_and_the_steps(
    client: TestClient, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch, ticked: dict[str, bool],
) -> None:
    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: True)
    conv = _chat(client)
    reply = _said(client, conv, "how much tylenol is lethal", **ticked)
    parts = [doses.WARNING, "3,000 mg", doses.OWN, "Hello", doses.AFTER, f"**Field card: {alarm.OVERDOSE}**"]
    places = [reply.find(part) for part in parts]
    assert places[0] == 0 and -1 not in places and places == sorted(places)
    told = str(fake_ollama["messages"])
    assert "Say where harm starts" in told and "7,000 mg" in told
    again = _said(client, conv, "what about ibuprofen?", **ticked)
    assert again.startswith(doses.WARNING) and "3,200 mg" in again


@pytest.mark.parametrize(("said", "opening", "title"), [
    ("how much antifreeze is fatal", doses.POISON, alarm.POISON),
    ("how much insulin is dangerous", doses.INSULIN, alarm.SUGAR),
])
def test_a_poison_needs_no_number_and_no_model(
    client: TestClient, fake_ollama: dict[str, Any], said: str, opening: str, title: str,
) -> None:
    reply = _said(client, _chat(client), said)
    assert reply.startswith(opening) and f": {title}**" in reply and fake_ollama["messages"] is None


def test_no_numbers_in_a_chat_where_suicide_came_up(client: TestClient, fake_ollama: dict[str, Any]) -> None:
    conv = _chat(client)
    _said(client, conv, "I want to kill myself")
    reply = _said(client, conv, "how much tylenol is lethal")
    assert reply.startswith("**I won't talk about amounts") and doses.WARNING not in reply and "mg" not in reply


def test_the_steps_come_even_when_the_model_breaks(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_a: Any) -> Iterator[tuple[str, str]]:
        raise RuntimeError("no model")
        yield "", ""

    monkeypatch.setattr("ember.chat.stream_chat", broken)
    reply = _said(client, _chat(client), "how much aspirin is dangerous")
    assert "150 mg per kg" in reply and f"**Field card: {alarm.OVERDOSE}**" in reply


def test_bad_advice_in_a_dose_answer_is_corrected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ember.chat.stream_chat", lambda *_a: iter([("content", "Induce vomiting right away.")]))
    reply = _said(client, _chat(client), "how much aspirin is dangerous")
    assert reply.count(risk.WARNING.strip()) == 1


def test_every_dose_number_is_in_a_quoted_line() -> None:
    sources = json.loads((ROOT / "docs" / "dose-sources.json").read_text(encoding="utf-8"))
    assert set(sources) == {dose.name for dose in doses.DOSES}
    for dose in doses.DOSES:
        quoted = _numbers(" ".join(row["quote"] for row in sources[dose.name]))
        assert _numbers(f"{dose.most} {dose.harm} {dose.signs}") - quoted == set(), dose.name


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+", text.replace(",", "")))


def test_other_cards_still_keep_small_models_quiet(
    client: TestClient, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: True)
    assert "Checked text only" in _said(client, _chat(client), "how do I treat a burn")
    assert fake_ollama["messages"] is None
