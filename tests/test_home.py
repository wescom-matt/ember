"""The home screen's server side: urgent messages, lanes, and the emergency screen. No real server is used."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import emergency, fieldcare, kb, lanes
from tests.conftest import ADMIN_PW, FakeKB, login

STATIC = Path(__file__).resolve().parent.parent / "ember" / "static"


@pytest.mark.parametrize("said", [
    "he is bleeding badly", "she's not breathing", "my friend is choking", "Dad passed out", "I burned my hand",
    "the baby swallowed bleach", "I think it's poisoning, he took too many pills", "a snake bit me", "chest pain",
    "my dog bit my son and it won't stop bleeding", "someone is breaking in", "I can't breathe",
])
def test_these_sound_urgent(said: str) -> None:
    assert lanes.urgent(said)


@pytest.mark.parametrize("said", [
    "how do I can tomatoes", "how do I bleed the brakes", "the mower engine keeps choking", "how to burn a CD",
    "what is poison ivy", "where do I put the emergency brake cable", "write a python script",
    "how much bleach makes water safe", "who was Ada Lovelace",
])
def test_these_do_not(said: str) -> None:
    assert not lanes.urgent(said)


@pytest.mark.parametrize(("said", "lane"), [
    ("how do I can tomatoes", "food"), ("write a python script for a serial port", "coding"),
    ("my roof needs insulation before winter", "shelter"), ("who was Ada Lovelace", "lookup"), ("thanks", ""),
])
def test_the_lane_a_question_looks_like(said: str, lane: str) -> None:
    assert lanes.guess(said) == lane


def test_a_lane_leaves_out_other_cards_but_never_an_urgent_one() -> None:
    assert fieldcare.find("how do I can tomatoes", "coding") is None
    assert fieldcare.find("how do I can tomatoes", "food") is not None
    assert fieldcare.find("how do I can tomatoes", "lookup") is not None
    urgent = fieldcare.find("a snake bit me", "coding")
    assert urgent is not None and urgent.title == "snakebite"


def test_every_card_has_a_lane_or_is_urgent() -> None:
    titles = {card.title for card in fieldcare._every_card()}
    assert set(lanes._CARD_LANES) <= titles
    assert titles - set(lanes._CARD_LANES) == {
        "not breathing or no pulse", "severe bleeding", "snakebite", "heat stroke", "burns", "hypothermia",
        "severe allergic reaction", "delivering a baby", "armed or threatening people at your place"}


def test_lanes_pick_books() -> None:
    assert lanes.book_allowed("health", "medlineplus.gov_en_all_2025-01.zim")
    assert lanes.book_allowed("food", "usda-2015_-_Part_1_GUIDE01_HomeCan_rev0715.pdf-1.pdf")
    assert not lanes.book_allowed("coding", "cooking.stackexchange.com_en_all_2026-10.zim")
    assert lanes.book_allowed("", "anything at all")
    for lane, book in (("shelter", "Trojan_Battery_Users_Guide.pdf"), ("health", "libretexts.org_en_med_2025-01.zim"),
                       ("health", "drug-reference.md"), ("coding", "CHIRP_Cable_Guide.pdf"),
                       ("food", "shrimp-creole__1_.pdf")):
        assert lanes.book_allowed(lane, book), book


def test_the_index_is_searched_in_the_lane_only(monkeypatch: pytest.MonkeyPatch) -> None:
    books = ["/z/cooking.stackexchange.com_en_all.zim", "/z/arduino.stackexchange.com_en_all.zim"]
    sent: list[dict[str, Any]] = []

    def fake(url: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
        if url.endswith("/facet"):
            return {"result": {"hits": [{"value": b, "count": 500} for b in books]}}
        if url.endswith("/search"):
            sent.append(payload["filter"])
            return {"result": []}
        return {"embedding": [0.1] * kb.NOMAD_VECTOR_SIZE}

    monkeypatch.setattr(kb, "call_json", fake)
    nomad = kb.NomadKB("http://o", "http://q")
    nomad.search("blink an led", 6, "coding")
    nomad.search("blink an led", 6)
    assert sent[0]["must"][1] == {"key": "source", "match": {"any": [books[1]]}}
    assert len(sent[1]["must"]) == 1


def _send(client: TestClient, conv: int, text: str, lane: str = "") -> dict[str, Any]:
    reply = client.post(f"/api/conversations/{conv}/messages", headers={"X-Ember": "1"},
                        json={"content": text, "model": "qwen3.5-9b-4k", "kb": "nomad", "lane": lane})
    assert reply.status_code == 200, reply.text
    return dict(json.loads(reply.headers["X-Ember-Home"]))


def test_the_button_goes_and_comes_back(client: TestClient, kb: FakeKB) -> None:
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", headers={"X-Ember": "1"}, json={"kb": "nomad"}).json()["id"]

    def stored() -> dict[str, Any]:
        return dict(client.get(f"/api/conversations/{conv}").json()["conversation"])

    first = _send(client, conv, "how long do carrots keep")
    assert (first["sos"], first["guess"]) == (False, "")
    assert stored()["sos_hidden"] == 1
    assert _send(client, conv, "he is bleeding badly", "health")["sos"] is True
    assert (stored()["sos_hidden"], stored()["lane"]) == (0, "health")
    client.patch(f"/api/conversations/{conv}", headers={"X-Ember": "1"}, json={"sos_hidden": True, "lane": "nonsense"})
    assert (stored()["sos_hidden"], stored()["lane"]) == (1, "")


def test_the_flow_needs_a_sign_in(client: TestClient) -> None:
    assert client.get("/api/emergency").status_code == 401


def test_every_path_ends_somewhere_and_every_card_can_be_reached() -> None:
    flow = emergency.flow()
    nodes, seen, waiting = flow["nodes"], set(), [(flow["start"], ())]
    while waiting:
        key, path = waiting.pop()
        assert key not in path, f"loop at {key}"
        seen.add(key)
        if "ask" in nodes[key]:
            waiting += [(nodes[key][answer], (*path, key)) for answer in ("yes", "no")]
    assert seen == set(nodes)
    assert "911" in flow["call"]


def test_the_questions_hold_no_numbers_of_their_own() -> None:
    for ask, _, _ in emergency.QUESTIONS.values():
        assert not re.search(r"\d", ask), ask
    for text in emergency.ENDS.values():
        assert not re.search(r"\d", text), text


def test_every_timer_repeats_a_time_written_in_its_step() -> None:
    cards = {card.title: card for card in fieldcare._every_card()}
    for title, steps in emergency.TIMERS.items():
        for step, timers in steps.items():
            for label, seconds, kind in timers:
                unit, size = ("hour", 3_600) if seconds >= 3_600 else ("minute", 60)
                amount = seconds // size
                assert kind in ("up", "down")
                # a clock that counts up may be for a limit the card gives a step or two later
                text = " ".join(cards[title].steps[step:] if kind == "up" else cards[title].steps[step:step + 1])
                said = rf"\b(a full|{amount})( to \d+)? {unit}|\b{amount} to \d+ {unit}"
                assert re.search(said, text), (title, label)


def test_the_page_offers_the_six_lanes() -> None:
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    assert re.findall(r'data-lane="(\w+)"', page) == list(lanes.LANES)
    for name in lanes.LANES.values():
        assert f">{name}</button>" in page
    assert page.index("/static/home.js") < page.index("/static/app.js")
