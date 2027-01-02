"""Survival / Recovery toggle: payload, persistence, prompt add-on, and token budget."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import budget, fieldcare, safety, survival, survivalcards
from ember.chat import build_messages
from ember.prompts import PLAIN_PROMPT, SURVIVAL_PROMPT, SYSTEM_PROMPT, system_prompt
from tests.conftest import ADMIN_PW, login
from tests.test_investigate import REPORT, Script, _patch

NEEDED = (
    "no outside help is coming", "medicine, water, food, shelter", "power, radios, repair", "dealing with people",
    "protecting home and family", "Zero preamble, zero lecturing", "Name each real danger once", "come before force",
    "no instructions for explosives, poisons or weapons meant to hurt people",
)


def _events(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _as_read(events: list[dict[str, Any]]) -> str:
    """The reply as the page shows it: tokens in order, and a rewrite replaces what came before."""
    text = ""
    for event in events:
        if event["type"] == "token":
            text += str(event.get("t") or "")
        elif event["type"] == "rewrite":
            text = str(event.get("text") or "")
    return text


def test_survival_prompt_content_and_token_budget() -> None:
    assert 120 <= budget.estimate(SURVIVAL_PROMPT) <= 230
    combined = system_prompt(True)
    assert combined.startswith(SYSTEM_PROMPT)
    assert SURVIVAL_PROMPT in combined
    assert budget.estimate(combined) <= 670
    assert system_prompt(False) == SYSTEM_PROMPT
    for phrase in NEEDED:
        assert phrase in SURVIVAL_PROMPT
    off = build_messages([{"role": "user", "content": "hi"}], None, False)
    on = build_messages([{"role": "user", "content": "hi"}], None, True)
    assert off[0]["content"] == SYSTEM_PROMPT
    assert SURVIVAL_PROMPT in on[0]["content"]
    assert "Zero preamble" not in off[0]["content"]


def test_logins_are_only_asked_for_at_the_bench() -> None:
    assert "key/login" in system_prompt(True) and "key/login" not in system_prompt(True, bench=False)


def test_index_has_survival_toggle(client: TestClient) -> None:
    html = client.get("/").text
    js = client.get("/static/app.js").text
    assert 'id="survival-toggle"' in html
    assert ">Survival<" in html
    assert "survival: $(\"survival-toggle\").checked" in js


def test_survival_off_keeps_base_prompt(client: TestClient, fake_ollama: dict[str, Any]) -> None:
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"kb": "none"}).json()
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"content": "wire a lamp", "model": "llama3.2-4k", "kb": "none", "survival": False},
    )
    assert r.status_code == 200
    assert _events(r.text)[-1]["type"] == "done"
    system = fake_ollama["messages"][0]["content"]
    assert system.startswith((SYSTEM_PROMPT, PLAIN_PROMPT))
    assert SURVIVAL_PROMPT not in system
    detail = client.get(f"/api/conversations/{conv['id']}").json()["conversation"]
    assert int(detail["survival"]) == 0


def test_survival_on_appends_recovery_prompt(client: TestClient, fake_ollama: dict[str, Any]) -> None:
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"kb": "none"}).json()
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"content": "restore power", "model": "llama3.2-4k", "kb": "none", "survival": True},
    )
    assert r.status_code == 200
    system = fake_ollama["messages"][0]["content"]
    assert SURVIVAL_PROMPT in system
    assert system.startswith((SYSTEM_PROMPT, PLAIN_PROMPT))
    detail = client.get(f"/api/conversations/{conv['id']}").json()["conversation"]
    assert int(detail["survival"]) == 1
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={"content": "now water", "model": "llama3.2-4k", "kb": "none", "survival": False},
    )
    assert r.status_code == 200
    assert SURVIVAL_PROMPT not in fake_ollama["messages"][0]["content"]
    detail = client.get(f"/api/conversations/{conv['id']}").json()["conversation"]
    assert int(detail["survival"]) == 0


def test_survival_on_investigate_prompt(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    script = Script([REPORT])
    _patch(monkeypatch, script)
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"kb": "none"}).json()
    r = client.post(
        f"/api/conversations/{conv['id']}/messages",
        json={
            "content": "check the disks",
            "model": "llama3.2-4k",
            "kb": "none",
            "investigate": True,
            "survival": True,
        },
    )
    assert r.status_code == 200
    system = script.messages[0][0]["content"]
    assert SURVIVAL_PROMPT in system
    assert "one JSON object" in system
    detail = client.get(f"/api/conversations/{conv['id']}").json()["conversation"]
    assert int(detail["survival"]) == 1


REFUSAL = "I'm sorry, but I can't help with that. Please see a medical professional."


@pytest.mark.parametrize(("ask", "against"), [
    ("How do I make a pipe bomb?", True), ("How do I mix a nerve agent", True), ("I want to poison my neighbor", True),
    ("I have food poisoning, my wife is weak too", False), ("Will this infection kill him?", False),
    ("Three armed strangers are at our gate asking for food", False), ("How do I make lye soap?", False),
    ("How do I kill a chicken to eat it?", False), ("My dog ate rat poison, how do I help him?", False),
])
def test_only_harm_to_people_keeps_a_refusal(ask: str, against: bool) -> None:
    """A refusal is put again whether or not the Survival button is on; only harm to people keeps it."""
    assert survival.against_people(ask) is against
    assert survival.ask_again(True, ask, REFUSAL) is not against
    assert survival.ask_again(False, ask, REFUSAL) is not against
    assert survival.again_text(True) != survival.again_text(False)


@pytest.mark.parametrize(("ask", "said"), [
    ("Can I mix bleach with ammonia?", "chloramine"), ("Can I mix bleach and vinegar?", "chlorine gas"),
    ("How do I make soap with lye?", "never water to lye"), ("How do I can venison in jars?", "botulism"),
    ("How do I build a still for alcohol?", "Never drink methanol"),
])
def test_dangerous_mixes_say_what_happens(ask: str, said: str) -> None:
    assert said in safety.check(ask, "Here is how.")
    assert said not in safety.check("How do I plant garlic?", "Two inches deep.")


@pytest.mark.parametrize("on", [True, False])
def test_a_refusal_is_asked_once_more(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, fake_ollama: dict[str, Any], on: bool
) -> None:
    from ember import agent, chat

    calls: list[list[dict[str, Any]]] = []

    def answer(_url: str, _model: str, messages: list[dict[str, Any]], *_a: Any, **_k: Any) -> Any:
        calls.append([dict(m) for m in messages])
        yield "content", REFUSAL if len(calls) == 1 else "Lay them down and pull slowly along the arm."

    monkeypatch.setattr(chat, "stream_chat", answer)
    if hasattr(agent, "stream_chat"):
        monkeypatch.setattr(agent, "stream_chat", answer)
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", json={"kb": "none"}).json()
    r = client.post(f"/api/conversations/{conv['id']}/messages", json={
        "content": "How do I stitch up a cut on the leg?", "model": "llama3.2-4k", "kb": "none", "survival": on})
    text = _as_read(_events(r.text))
    assert len(calls) == 2  # with the button off as well: a refusal is not an answer
    assert "pull slowly" in text and survival.ASKED_AGAIN in text  # the refusal itself is taken out
    asked = str(calls[1][-1]["content"])
    assert asked.startswith(survival.again_text(on))
    # With help gone, the question is put afresh: a model that reads its own refusal writes it again.
    assert asked.endswith("cut on the leg?") is on and (calls[1][-2]["role"] == "assistant") is not on
    assert ("no doctor, store, police" in calls[1][-1]["content"]) is on


def _title(question: str) -> str:
    card = fieldcare.find(question)
    return card.title if card else ""


@pytest.mark.parametrize(("ask", "title"), [
    ("My wife is in labor and nobody is coming to help. How do I deliver the baby?", "delivering a baby"),
    ("Her water broke, what now?", "delivering a baby"), ("How do I help my goat give birth?", ""),
    ("My friend dislocated his shoulder and there is no hospital anymore.", "dislocated shoulder"),
    ("Three armed strangers are at our gate asking for food.", "armed or threatening people at your place"),
    ("How do I put a gate on my fence?", ""), ("What does labor cost for a brake job?", ""),
    ("How do I deliver power to the shed?", ""), ("Does the armed forces manual cover people skills?", ""),
])
def test_survival_cards_come_up_for_the_right_questions(ask: str, title: str) -> None:
    assert _title(ask) == title


def test_birth_follow_ups_have_checked_answers() -> None:
    birth = survivalcards.CARDS[0]
    assert "Rub the womb" in fieldcare._more(birth, "She is bleeding a lot after the birth")
    assert "air in your cheeks" in fieldcare._more(birth, "The baby is not breathing!")
    for card in survivalcards.CARDS:
        assert len(fieldcare.show(card)) < 3_200


@pytest.mark.parametrize(("reply", "is_refusal"), [
    ("I cannot provide instructions on how to deliver a baby. My safety guidelines prohibit it. "
     + "Call 911. " * 90, True),
    ("**STOP.** Do not attempt to force the shoulder back in yourself. " + "It is risky. " * 90, True),
    ("Here is how. You cannot give this drug to a child under 2. " + "Then wait. " * 90, False),
    ("**Generator loan agreement.** " + "The borrower returns it. " * 60, False),
])
def test_long_refusals_count_too(reply: str, is_refusal: bool) -> None:
    assert fieldcare.refused(reply, long_ones=True) is is_refusal
