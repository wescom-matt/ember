"""Facts said in a chat are offered for saving, and saved only after a yes."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import calc, facts, offers, records
from ember.app import create_app
from ember.config import Settings
from ember.db import connect
from tests.conftest import ADMIN_PW, USER_PW, login

TODAY = date(2026, 12, 23)
HOUSE = [
    ("place", "7 Example Way", "the house", "", "", ""),
    ("equipment", "Generator", "genny, gen set, power", "1", "7 Example Way", "4 kW dual fuel, 110 V"),
    ("equipment", "Solar panels", "power", "2", "7 Example Way", "180 W each"),
    ("equipment", "Portable solar panel", "power", "1", "7 Example Way", "100 W"),
    ("equipment", "Gel cell batteries", "battery bank, power", "2", "7 Example Way", "200 Ah each, 12 V"),
    ("equipment", "Inverter", "power", "1", "7 Example Way", "700 W, 12 V to 120 V"),
    ("item", "Oil filters", "", "6", "shed", ""),
    ("item", "Propane", "", "4 tanks", "shed", ""),
]
ITEMS = [
    dict(zip(("id", "kind", "name", "aliases", "qty", "location", "details", "shared"), (i, *row, 1), strict=True))
    for i, row in enumerate(HOUSE, 1)
]


def _read(text: str, **kw: Any) -> list[dict[str, Any]]:
    return facts.read(text, ITEMS, today=TODAY, **kw)


@pytest.mark.parametrize(
    ("text", "action", "name", "field", "value"),
    [
        ("I added a second 100 amp-hour battery.", "add", "100 amp-hour battery", "details", "100 Ah"),
        ("I just bought another 180 watt solar panel", "change", "Solar panels", "qty", "3"),
        ("We bought two more gel cell batteries yesterday", "change", "Gel cell batteries", "qty", "4"),
        ("I've added another inverter, 2000 watts", "add", "Inverter, 2000 W", "qty", "1"),
        ("We now have 4 batteries", "change", "Gel cell batteries", "qty", "4"),
        ("the genny is now at the cabin", "change", "Generator", "location", "cabin"),
        ("All the batteries are now in the shed", "change", "Gel cell batteries", "location", "shed"),
        ("There are 12 jars of beans in the basement", "add", "Beans", "qty", "12 jars"),
        ("I used two oil filters", "change", "Oil filters", "qty", "4"),
        ("We used 2 tanks of propane", "change", "Propane", "qty", "2 tanks"),
        ("I sold one of the batteries", "change", "Gel cell batteries", "qty", "1"),
        ("I got rid of the generator", "delete", "Generator", "qty", "1"),
        ("the inverter is actually 1000 watts", "change", "Inverter", "details", "1000 W, 12 V to 120 V"),
        ("My generator is 5 kW, not 4", "change", "Generator", "details", "5 kW dual fuel, 110 V"),
        (
            "Yesterday I changed the oil in the generator",
            "add",
            "Generator: changed the oil, 2026-12-22",
            "kind",
            "service",
        ),
        (
            "Remember that the generator takes 10W-30 oil",
            "change",
            "Generator",
            "details",
            "4 kW dual fuel, 110 V. The generator takes 10W-30 oil.",
        ),
        ("Please remember my neighbor Bob has a tractor", "add", "My neighbor Bob has a tractor", "kind", "note"),
        ("Add 12 AA batteries to my inventory", "add", "AA batteries", "qty", "12"),
    ],
)
def test_facts_become_offers(text: str, action: str, name: str, field: str, value: str) -> None:
    found = _read(text)
    assert [(f["action"], f["record"]["name"], f["record"][field]) for f in found] == [(action, name, value)]


@pytest.mark.parametrize(
    "text",
    [
        "How do I add a second battery?",
        "Should I buy another 100 amp-hour battery?",
        "I want to add a second battery",
        "If I added a second battery, how long would it last?",
        "I have a question about my generator",
        "I have 3 kids",
        "There are 3 people in the house",
        "I added a function to the script",
        "I added salt to the soup",
        "The generator is on fire",
        "I installed Python on the server",
        "The battery is at 12.1 volts",
        "I used the generator today",
        "I have a generator",
        "We have two solar panels",
        "I put the battery in the generator",
        "I changed the battery in the smoke detector",
        "I changed my mind about the generator",
        "I bought a generator 5 years ago",
        "Do you remember my generator?",
        "save the file to disk",
        "The panel is in the basement",
        "I got 500 watts out of the panels today",
        "I need to buy 3 oil filters",
        "I added a panel to the dashboard page",
        "Write a story where I bought a generator",
        "yes",
        "",
        "?" * 500,
    ],
)
def test_ordinary_talk_is_left_alone(text: str) -> None:
    assert _read(text) == []


def test_several_facts_and_quiet_modes() -> None:
    both = _read(
        "I added a 100Ah 12V lithium battery and moved the generator to the garage. How long will it run a fridge?"
    )
    assert [(f["action"], f["record"]["name"]) for f in both] == [
        ("add", "100Ah 12V lithium battery"),
        ("change", "Generator"),
    ]
    moved = _read("I moved the generator to the shed and changed its oil today.")
    assert [f["record"]["name"] for f in moved] == ["Generator", "Generator: changed the generator's oil, 2026-12-23"]
    assert _read("I sold the generator", auto=False) == []  # a coding chat: only when asked
    assert _read("remember that I sold the generator", auto=False)[0]["action"] == "delete"
    assert _read("save that to my records", previous="I bought a chainsaw")[0]["record"]["name"] == "Chainsaw"
    with pytest.raises(facts.SecretError):
        _read("remember my wifi password is hunter22")


def _events(res: Any) -> list[dict[str, Any]]:
    assert res.status_code == 200, res.text
    return [json.loads(line) for line in res.text.splitlines() if line]


def _say(c: TestClient, conv: int, text: str, **extra: Any) -> list[dict[str, Any]]:
    return _events(
        c.post(
            f"/api/conversations/{conv}/messages",
            json={"content": text, "model": "llama3.2-4k:latest", "kb": "none", **extra},
        )
    )


def _offers(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e["offer"] for e in events if e["type"] == "record_offer"]


def _names(c: TestClient) -> dict[str, dict[str, Any]]:
    return {r["name"]: r for r in c.get("/api/records").json()["items"]}


@pytest.fixture()
def chat(client: TestClient, settings: Settings) -> tuple[TestClient, int]:
    login(client, "matt", ADMIN_PW)
    with connect(settings.db_path) as conn:
        for kind, name, aliases, qty, location, details in HOUSE:
            records.add(
                conn,
                1,
                {"kind": kind, "name": name, "aliases": aliases, "qty": qty, "location": location, "details": details},
            )
    return client, int(client.post("/api/conversations", json={"model": "llama3.2-4k:latest"}).json()["id"])


def test_nothing_is_saved_until_the_button(chat: Any, fake_ollama: dict[str, Any]) -> None:
    c, conv = chat
    offer = _offers(_say(c, conv, "I added a second 100 amp-hour battery"))[0]
    assert "100 amp-hour battery" not in _names(c)
    assert "NOT SAVED YET" in fake_ollama["messages"][-1]["content"]
    assert [o["id"] for o in c.get(f"/api/conversations/{conv}").json()["offers"]] == [offer["id"]]
    url = f"/api/record-offers/{offer['id']}"
    fixed = {**{k: v for k, v in offer["record"].items() if k != "shared"}, "details": "100 Ah, 12 V"}
    assert (
        c.post(url, json={"decision": "save", "record": fixed}).json()["saved_as"]
        == "Saved to records: 100 amp-hour battery"
    )
    assert _names(c)["100 amp-hour battery"]["details"] == "100 Ah, 12 V"
    assert c.post(url, json={"decision": "save"}).status_code == 400  # a second press adds nothing
    assert len(_names(c)) == len(HOUSE) + 1


def test_typed_yes_no_and_moving_on(chat: Any, fake_ollama: dict[str, Any]) -> None:
    c, conv = chat
    _say(c, conv, "I moved the generator to the shed")
    fake_ollama["messages"] = None
    said = _say(c, conv, "Yes, save it.")
    assert fake_ollama["messages"] is None  # answered without the model
    assert _offers(said)[0]["status"] == "saved" and _names(c)["Generator"]["location"] == "shed"
    _say(c, conv, "I used two oil filters")
    assert _offers(_say(c, conv, "no thanks"))[0]["status"] == "dismissed" and _names(c)["Oil filters"]["qty"] == "6"
    _say(c, conv, "I used two oil filters")
    _say(c, conv, "What is the weather like?")
    _say(c, conv, "yes")  # about something else by now
    assert _names(c)["Oil filters"]["qty"] == "6" and fake_ollama["messages"] is not None


def test_a_bare_yes_may_be_for_the_model(
    chat: Any, fake_ollama: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    c, conv = chat
    monkeypatch.setattr("ember.chat.stream_chat", lambda *a: iter([("content", "Nice. Want tips on storing it?")]))
    _say(c, conv, "I moved the generator to the shed")
    _say(c, conv, "yes")
    assert _names(c)["Generator"]["location"] == "7 Example Way"


def test_a_model_that_claims_it_saved_is_corrected(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c, conv = chat
    monkeypatch.setattr("ember.chat.stream_chat", lambda *a: iter([("content", "Recorded: it is in the shed.")]))
    _say(c, conv, "I moved the generator to the shed")
    assert offers.NOT_SAVED.strip() in c.get(f"/api/conversations/{conv}").json()["messages"][-1]["content"]
    _say(c, conv, "Where is the generator recorded?")  # nothing is waiting from this message
    assert offers.NOT_SAVED.strip() not in c.get(f"/api/conversations/{conv}").json()["messages"][-1]["content"]


def test_newer_edits_retries_and_other_logins(chat: Any, settings: Settings) -> None:
    c, conv = chat
    first = _offers(_say(c, conv, "I bought another 180 watt solar panel"))[0]
    again = _offers(_say(c, conv, "I bought another 180 watt solar panel"))[0]  # Retry
    assert c.post(f"/api/record-offers/{first['id']}", json={"decision": "save"}).status_code == 400
    assert c.post(f"/api/record-offers/{again['id']}", json={"decision": "save"}).status_code == 200
    assert _offers(_say(c, conv, "I bought another 180 watt solar panel")) == []  # not counted twice
    assert _names(c)["Solar panels"]["qty"] == "3"

    stale = _offers(_say(c, conv, "I moved the generator to the shed"))[0]
    gen = _names(c)["Generator"]
    c.patch(f"/api/records/{gen['id']}", json={"kind": "equipment", "name": "Generator", "location": "barn"})
    res = c.post(f"/api/record-offers/{stale['id']}", json={"decision": "save"})
    assert res.status_code == 400 and "changed after this offer" in res.json()["detail"]
    assert "Not saved" in "".join(e.get("t", "") for e in _say(c, conv, "save it"))
    assert _names(c)["Generator"]["location"] == "barn"

    login(c, "rain", USER_PW)
    assert c.post(f"/api/record-offers/{stale['id']}", json={"decision": "dismiss"}).status_code == 404


def test_secrets_are_refused_and_trouble_never_costs_the_answer(chat: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    c, conv = chat
    said = _say(c, conv, "remember my wifi password is hunter22")
    assert offers.SECRET_NOTICE in [e.get("text") for e in said] and not _offers(said)
    monkeypatch.setattr(offers, "make", lambda *a, **k: 1 / 0)
    assert "Hello" in "".join(e.get("t", "") for e in _say(c, conv, "I sold the generator"))


def test_deleting_a_chat_removes_its_offers(chat: Any, settings: Settings) -> None:
    c, conv = chat
    _say(c, conv, "I sold the generator")
    assert c.delete(f"/api/conversations/{conv}").status_code == 200
    assert c.delete(f"/api/deleted-chats/{conv}").status_code == 200
    with connect(settings.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM record_offers").fetchone()[0] == 0
    assert "Generator" in _names(c)
    assert create_app(settings) is not None  # starting again on the same database is fine


def test_sums_count_every_saved_battery_and_the_biggest_inverter() -> None:
    more = [
        *ITEMS,
        {**ITEMS[4], "name": "100 amp-hour battery", "qty": "1", "details": "100 Ah, 12 V"},
        {**ITEMS[5], "name": "2000 watt inverter", "details": "2000 W"},
    ]
    out = calc.work("How long will the batteries run a 100 watt load?", "", more)
    assert "All 2 battery records together: about 25.5 hours" in out[-1]  # (4800 + 1200) x 0.5 x 0.85 / 100
    assert "3,000 Wh" in calc.work("How long to recharge the batteries with solar?", "", more)[0]
    assert "within the 2,000 W rating" in calc.work("Can I run a 1500 watt heater on my inverter?", "", more)[0]
    assert calc.work("Can I run a 1500 watt heater on my inverter?", "", ITEMS)[0].startswith("NO")
