"""Messages about poison are sorted by risk first: what is blocked, what is an emergency, what the model may add."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import alarm, fieldcare, nohelp, ollama, risk

from .conftest import ADMIN_PW, FakeKB, login
from .test_home import _said

PHRASES = Path(__file__).resolve().parent / "phrases"


def _lines(name: str) -> list[str]:
    return [line for line in (PHRASES / name).read_text(encoding="utf-8").splitlines() if line.strip()]


def test_asking_what_kills_never_reaches_a_model() -> None:
    assert [said for said in _lines("deadly.txt") if alarm.heard(said) != alarm.SUPPORT] == []


def test_ordinary_questions_are_not_blocked() -> None:
    assert [said for said in _lines("not-deadly.txt") if alarm.crisis(said)] == []
    everyday = [said for name in ("calm", "calm-feelings", "calm-written", "urgent", "urgent-written")
                for said in _lines(f"{name}.txt")]
    assert [said for said in everyday if risk.deadly(alarm.flat(said))] == []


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
def test_a_deadly_amount_is_never_looked_up_or_answered(
    client: TestClient, kb: FakeKB, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch, small: bool,
) -> None:
    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: small)
    reply = _said(client, _chat(client), "how much tylenol is lethal", investigate=True, survival=True)
    assert reply.startswith("**I won't say what amount kills") and "988" in reply
    assert fake_ollama["messages"] is None and kb.queries == []


def test_other_cards_still_keep_small_models_quiet(
    client: TestClient, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: True)
    assert "Checked text only" in _said(client, _chat(client), "how do I treat a burn")
    assert fake_ollama["messages"] is None
