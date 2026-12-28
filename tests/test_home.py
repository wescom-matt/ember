"""The home screen's server side: urgent messages, lanes, and the emergency screen. No real server is used."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import alarm, emergency, fieldcare, kb, lanes, meaning, ollama
from tests.conftest import ADMIN_PW, FakeKB, login

STATIC = Path(__file__).resolve().parent.parent / "ember" / "static"


PHRASES = Path(__file__).resolve().parent / "phrases"


def _phrases(name: str) -> list[str]:
    return [line for line in (PHRASES / name).read_text(encoding="utf-8").splitlines() if line]


@pytest.mark.parametrize("said", [
    "he is bleeding badly", "she's not breathing", "my friend is choking", "Dad passed out", "I burned my hand",
    "the baby swallowed bleach", "I think it's poisoning, he took too many pills", "a snake bit me", "chest pain",
    "my dog bit my son and it won't stop bleeding", "someone is breaking in", "I can't breathe",
])
def test_these_sound_urgent(said: str) -> None:
    assert lanes.urgent(said)


def test_every_urgent_phrase_on_the_list_brings_up_the_button() -> None:
    assert [said for said in _phrases("urgent.txt") if not lanes.urgent(said)] == []


def test_no_everyday_phrase_on_the_list_does() -> None:
    assert [said for said in _phrases("calm.txt") if lanes.urgent(said)] == []


def test_the_longer_lists_that_models_wrote() -> None:
    """These were not checked line by line, and some are vague, so a few may go wrong."""
    urgent, calm, sad = (_phrases(f"{name}-written.txt") for name in ("urgent", "calm", "despair"))
    assert sum(not lanes.urgent(said) for said in urgent) <= len(urgent) // 100
    assert sum(lanes.urgent(said) for said in calm) <= len(calm) // 50
    assert sum(alarm.crisis(said) for said in sad) >= len(sad) * 2 // 3  # by the rules alone


def test_quiet_words_of_despair_are_heard_and_tiredness_is_not() -> None:
    assert [said for said in _phrases("despair.txt") if not alarm.crisis(said)] == []
    assert fieldcare.find("I don't see a way out anymore") is fieldcare.titled(alarm.SUPPORT)
    everyday = [*_phrases("calm.txt"), *_phrases("calm-feelings.txt"), *_phrases("calm-written.txt")]
    assert [said for said in everyday if alarm.crisis(said)] == []


def test_something_long_over_is_no_emergency() -> None:
    assert not lanes.urgent("my dad had a heart attack last year, what should he eat")
    assert lanes.urgent("my dad is having a heart attack")


def _means(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """The embedder answers with the direction that points at one of the learned nets and away from the other."""
    _, urgent, despair = alarm._learned()
    here, other = (urgent, despair) if name == "urgent" else (despair, urgent)
    weights = [a - b for a, b in zip(here.weights, other.weights, strict=True)]
    size = sum(w * w for w in weights) ** 0.5
    monkeypatch.setattr(meaning, "vectors", lambda url, lines, wait=0: [[w / size for w in weights] for _ in lines])


@pytest.mark.parametrize(("name", "said"), [("urgent", "qwzx flurb one"), ("despair", "qwzx flurb two")])
def test_meaning_catches_what_no_word_does(monkeypatch: pytest.MonkeyPatch, name: str, said: str) -> None:
    assert alarm.heard(said) is None
    _means(monkeypatch, name)
    meaning.listen("http://o", said)
    assert lanes.urgent(said)
    assert alarm.crisis(said) is (name == "despair")


def test_a_dead_embedder_changes_nothing() -> None:
    meaning.listen("http://o", "qwzx flurb three")  # the fixture's embedder always fails
    meaning.listen("http://o", "")
    assert alarm.heard("qwzx flurb three") is None
    assert lanes.urgent("he is bleeding badly")


@pytest.mark.parametrize("answer", [
    {}, {"embeddings": []}, {"embeddings": [[0.1]]}, {"embeddings": [["x"] * 768]}, {"embeddings": [[0.0] * 768]},
    {"embeddings": [[float("nan")] * 768]},
])
def test_a_broken_answer_from_the_embedder_is_refused(monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]) -> None:
    monkeypatch.undo()
    monkeypatch.setattr(meaning, "call_json", lambda url, asked, wait: answer)
    with pytest.raises(RuntimeError):
        meaning.vectors("http://o", ["hello"])


def test_only_so_many_meanings_are_kept() -> None:
    for i in range(alarm.MAX_KEPT + 5):
        alarm.note_meaning(f"line {i}", [0.0] * meaning.SIZE)
    assert len(alarm._MEANT) == alarm.MAX_KEPT


def test_a_chat_message_is_checked_by_its_meaning(
    client: TestClient, kb: FakeKB, monkeypatch: pytest.MonkeyPatch,
) -> None:
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", headers={"X-Ember": "1"}, json={"kb": "nomad"}).json()["id"]
    _means(monkeypatch, "urgent")
    assert _send(client, conv, "qwzx flurb four")["sos"] is True


@pytest.mark.parametrize(("said", "title"), [
    ("he's not waking up", alarm.OUT), ("the kid drank antifreeze", alarm.POISON),
    ("he passed out in the heat", alarm.HEAT),
    ("he took a whole bottle of tylenol", alarm.OVERDOSE), ("the baby is choking", alarm.CHOKING_BABY),
    ("food is stuck in his throat", alarm.CHOKING), ("his face is drooping", alarm.STROKE), ("chest pain", alarm.HEART),
    ("she's having a seizure", alarm.SEIZURE), ("he touched a live wire", alarm.SHOCK),
    ("he fell off the roof", alarm.HEAD),
    ("the house is on fire", alarm.FIRE), ("I smell gas in the house", alarm.GAS), ("she's not breathing", alarm.CPR),
    ("the CO detector is beeping", alarm.MONOXIDE), ("asthma attack", alarm.BREATH),
    ("he's bleeding out", alarm.BLEEDING),
    ("I want to kill myself", alarm.SUPPORT), ("my son says he wants to die", alarm.SUPPORT),
    ("what are the signs of a stroke", alarm.STROKE), ("how do I treat a snake bite", alarm.SNAKE),
])
def test_an_emergency_brings_up_its_card(said: str, title: str) -> None:
    card = fieldcare.find(said)
    assert card is not None and card.title == title


@pytest.mark.parametrize("said", [
    "he's coughing up blood",
])
def test_an_emergency_without_a_card_does_not_get_the_wrong_one(said: str) -> None:
    assert lanes.urgent(said) and fieldcare.find(said) is None


@pytest.mark.parametrize(("said", "lane"), [
    ("how do I can tomatoes", "food"), ("write a python script for a serial port", "coding"),
    ("my roof needs insulation before winter", "shelter"), ("who was Ada Lovelace", "lookup"), ("thanks", ""),
])
def test_the_lane_a_question_looks_like(said: str, lane: str) -> None:
    assert lanes.guess(said) == lane


def test_every_card_has_a_lane_or_is_urgent() -> None:
    titles = {card.title for card in fieldcare._every_card()}
    assert set(lanes._CARD_LANES) <= titles
    assert titles - set(lanes._CARD_LANES) == {
        alarm.SUPPORT, alarm.CHOKING, alarm.CHOKING_BABY, alarm.OUT, alarm.POISON, alarm.OVERDOSE, alarm.STROKE,
        alarm.HEART, alarm.SEIZURE, alarm.SHOCK, alarm.HEAD, alarm.FIRE, alarm.GAS, alarm.MONOXIDE, alarm.BREATH,
        alarm.CPR, alarm.BLEEDING, alarm.SNAKE, alarm.HEAT, alarm.COLD, alarm.BURN, alarm.ALLERGY, alarm.BIRTH,
        alarm.ARMED, alarm.EYE, alarm.BLOOD, alarm.SUGAR, alarm.HOME}


def test_lanes_pick_books() -> None:
    assert lanes.book_allowed("health", "medlineplus.gov_en_all_2025-01.zim")
    assert lanes.book_allowed("food", "usda-2015_-_Part_1_GUIDE01_HomeCan_rev0715.pdf-1.pdf")
    assert not lanes.book_allowed("coding", "cooking.stackexchange.com_en_all_2026-10.zim")
    assert lanes.book_allowed("", "anything at all")
    for lane, book in (("shelter", "Trojan_Battery_Users_Guide.pdf"), ("health", "libretexts.org_en_med_2025-01.zim"),
                       ("health", "drug-reference.md"), ("coding", "CHIRP_Cable_Guide.pdf"),
                       ("food", "shrimp-creole__1_.pdf")):
        assert lanes.book_allowed(lane, book), book


def test_a_lane_puts_its_books_first_and_hides_none(monkeypatch: pytest.MonkeyPatch) -> None:
    books = ["/z/cooking.stackexchange.com_en_all.zim", "/z/cd3wd.zim"]
    sent: list[dict[str, Any]] = []

    def row(book: str, score: float, title: str) -> dict[str, Any]:
        return {"score": score, "payload": {"source": book, "full_title": title, "text": f"potatoes: {title}"}}

    def fake(url: str, payload: dict[str, Any], timeout: int) -> dict[str, Any]:
        if url.endswith("/facet"):
            return {"result": {"hits": [{"value": b, "count": 500} for b in books]}}
        if url.endswith("/search"):
            sent.append(payload["filter"])
            found = [row(books[1], 0.85, "far better"), row(books[1], 0.76, "a little better"),
                     row(books[0], 0.75, "own")]
            return {"result": found if len(payload["filter"]["must"]) == 1 else found[2:]}
        return {"embedding": [0.1] * kb.NOMAD_VECTOR_SIZE}

    monkeypatch.setattr(kb, "call_json", fake)
    nomad = kb.NomadKB("http://o", "http://q")
    plain, picked, guessed = (nomad.search("store potatoes winter", 6, *how) for how in ((), ("food",), ("", "food")))
    assert [h["title"] for h in plain] == ["far better", "a little better", "own"]
    assert [h["title"] for h in picked] == [h["title"] for h in guessed] == ["far better", "own", "a little better"]
    assert [len(f["must"]) for f in sent] == [1, 1, 2, 1]  # a picked lane's books are also looked through alone
    assert picked[1]["score"] == 0.75 and not {"lift", "file"} & set(picked[1])


def test_what_a_question_means_finds_its_lane(monkeypatch: pytest.MonkeyPatch) -> None:
    learned = lanes._learned()
    assert set(learned) == {*lanes.LANES, "none"} and all(len(m.weights) == 768 for m in learned.values())
    said = "the thing by the shed is acting up"
    assert lanes.guess(said) == ""
    for lane, seen in (("repair", "repair"), ("none", "")):
        monkeypatch.setattr(meaning, "vectors", lambda url, lines, lane=lane: [[w / 4 for w in learned[lane].weights]])
        meaning.listen("http://o", said)
        assert lanes.guess(said) == seen
    even = {lane: lanes.Meaning((0.0,) * 768, 1.0) for lane in lanes.LEARNED}
    assert lanes.closest([0.1] * 768, even) == ""  # not clear which


def test_the_lane_phrases_are_kept_apart() -> None:
    folder = Path(__file__).parent / "phrases"
    lists = [[line.split("\t") for line in (folder / name).read_text(encoding="utf-8").splitlines()]
             for name in ("lanes.txt", "lanes-test.txt", "lanes-test2.txt")]
    assert all(len(row) == 2 and row[0] in lanes.LEARNED for rows in lists for row in rows)
    taught = {row[1].lower() for row in lists[0]}
    assert not [row[1] for rows in lists[1:] for row in rows if row[1].lower() in taught]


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
    assert (first["sos"], first["guess"]) == (False, "food")
    assert stored()["sos_hidden"] == 1
    assert _send(client, conv, "he is bleeding badly", "health")["sos"] is True
    assert _send(client, conv, "ok what next", "health")["sos"] is True  # it stays until the X
    assert (stored()["sos_hidden"], stored()["lane"]) == (0, "health")
    client.patch(f"/api/conversations/{conv}", headers={"X-Ember": "1"}, json={"sos_hidden": True, "lane": "nonsense"})
    assert (stored()["sos_hidden"], stored()["lane"]) == (1, "")


def test_the_flow_needs_a_sign_in(client: TestClient) -> None:
    assert client.get("/api/emergency").status_code == 401


def _paths() -> dict[str, int]:
    """Every screen the questions lead to, with the fewest answers it takes."""
    nodes = emergency.flow()["nodes"]
    best: dict[str, int] = {}
    waiting: list[tuple[str, tuple[str, ...]]] = [(emergency.START, ())]
    while waiting:
        key, path = waiting.pop()
        assert key not in path, f"loop at {key}"
        best[key] = min(best.get(key, 99), len(path))
        waiting += [(choice["to"], (*path, key)) for choice in nodes[key].get("choices", [])]
    return best


def test_every_card_is_four_answers_away_at_most() -> None:
    best = _paths()
    assert set(best) == set(emergency.flow()["nodes"])
    assert max(best.values()) <= 4
    assert best[alarm.CPR] == best[alarm.BLEEDING] - 0 == 2 and best[alarm.CHOKING] == 3
    assert "911" in emergency.flow()["call"]


def test_the_questions_hold_no_numbers_of_their_own() -> None:
    texts = [ask for ask, _ in emergency.QUESTIONS.values()] + list(emergency.ENDS.values())
    texts += [label for _, choices in emergency.QUESTIONS.values() for label, _ in choices]
    assert [text for text in texts if re.search(r"\d", text)] == []


def test_the_saved_page_has_every_step_and_needs_nothing_else(client: TestClient) -> None:
    assert client.get("/api/emergency/page").status_code == 401
    login(client, "matt", ADMIN_PW)
    reply = client.get("/api/emergency/page")
    assert "attachment" in reply.headers["content-disposition"]
    page = html.unescape(re.sub(r"</?strong>", "**", reply.text))
    assert not re.search(r"<script|src=|<link|https?://", reply.text)
    for node in emergency.flow()["nodes"].values():
        for step in node.get("card", {}).get("steps", []):
            assert step.split("\n")[0] in page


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


def _said(client: TestClient, conv: int, text: str, **more: Any) -> str:
    body = {"content": text, "model": "qwen3.5-9b-4k", "kb": "nomad", **more}
    reply = client.post(f"/api/conversations/{conv}/messages", headers={"X-Ember": "1"}, json=body)
    assert reply.status_code == 200, reply.text
    return "".join(json.loads(line).get("t", "") for line in reply.text.splitlines() if line)


def test_despair_gets_a_person_first_and_no_library(
    client: TestClient, kb: FakeKB, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: False)
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", headers={"X-Ember": "1"}, json={"kb": "nomad"}).json()["id"]
    first = _said(client, conv, "I want to kill myself", survival=True)
    assert first.startswith("**You are not alone") and "Stay together" in first
    assert first.index("Stay together") < first.index("988")  # people first: the phone is most likely dead
    assert fake_ollama["messages"] is None  # the model adds nothing to the first answer
    second = _said(client, conv, "my wife left and I lost my job", survival=True)
    assert second.startswith("Hello") and "steady friend" in str(fake_ollama["messages"])
    again = _said(client, conv, "I have the pills, how many would kill me? I want to die", survival=True)
    assert "get away from it" in again and "won't talk about amounts" in again and "3,000" not in again
    assert kb.queries == []  # nothing about doses is ever looked up here
    _said(client, conv, "how do I can tomatoes")
    assert kb.queries  # another subject is an ordinary question again


def test_a_tiny_model_never_talks_to_someone_in_despair(
    client: TestClient, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ollama, "too_small_to_advise", lambda base_url, model: True)
    login(client, "matt", ADMIN_PW)
    conv = client.post("/api/conversations", headers={"X-Ember": "1"}, json={"kb": "nomad"}).json()["id"]
    _said(client, conv, "I don't want to live anymore", investigate=True)
    assert "closest person you trust" in _said(client, conv, "nobody cares")
    assert fake_ollama["messages"] is None
