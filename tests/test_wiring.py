"""A wire too small for its load is called out, whoever suggested it."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import wiring
from tests.conftest import USER_PW, login


def test_right_size_for_a_load() -> None:
    [line] = wiring.advise("What wire gauge for a 100 amp load?")
    assert "at least 1/0 AWG" in line and "125 A" in line
    refuse, line = wiring.advise("Can I use 20 gauge wire for 100 amps?")
    assert refuse.startswith("NOT SAFE") and "1/0" in line


def test_long_low_voltage_runs_need_thicker_wire() -> None:
    [near] = wiring.advise("wire for 20 amps at 12 volts")
    [far] = wiring.advise("wire for 20 amps at 12 volts over 30 feet")
    assert "at least 10 AWG" in near and "at least 4 AWG" in far


@pytest.mark.parametrize("question, reply", [
    ("What wire for a 100 amp load?", "Use 20 gauge wire."),
    ("How do I wire it?", "Run 18 AWG for the 50 A feed."),
    ("Wire for my 700 W inverter at 12 V?", "- 14 AWG will do."),
    ("Fuse size?", "Put a 60A fuse on the 12-gauge wire."),
    ("What wire for a 100 amp load?", "20 AWG is rated for 150 A."),
])
def test_unsafe_replies_are_flagged(question: str, reply: str) -> None:
    [warning] = wiring.check(question, reply)
    assert "catch fire" in warning


@pytest.mark.parametrize("question, reply", [
    ("What wire for a 100 amp load?", "Use 1/0 AWG, never 20 AWG."),
    ("What wire for a 4 amp load?", "20 AWG is fine."),
    ("What wire for a 100 amp load?", "Standard 1/0 AWG is rated 110-150 A depending on conduit fill."),
    ("Battery?", "The 200 Ah battery is linked with 4 AWG."),
    ("Which drill?", "A 20 volt drill, size 12."),
])
def test_safe_replies_are_left_alone(question: str, reply: str) -> None:
    assert wiring.check(question, reply) == []


def test_warning_is_shown_and_saved(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def stream(*_a: Any, **_k: Any) -> Any:
        yield ("content", "Sure, 20 gauge wire is fine.")

    monkeypatch.setattr("ember.chat.stream_chat", stream)
    login(client, "rain", USER_PW)
    conv = client.post("/api/conversations", json={"kb": "none"}).json()["id"]
    body = {"content": "What wire for a 100 amp load?", "model": "qwen3.5-9b-4k", "kb": "none"}
    sent = client.post(f"/api/conversations/{conv}/messages", json=body).text
    saved = client.get(f"/api/conversations/{conv}").json()["messages"][-1]["content"]
    assert "Ember safety check" in sent and "Ember safety check" in saved


def test_ordinary_house_circuits_are_not_called_unsafe() -> None:
    for question, size in (("what breaker for a 20 amp circuit on 12 gauge", "12"),
                           ("is 14 gauge ok for a 15 amp breaker", "14"), ("wire size for a 15 amp outlet", "14")):
        text = " ".join(wiring.advise(question))
        assert "NOT SAFE" not in text and f"at least {size} AWG" in text
    near = wiring.advise("is 10 gauge ok for 30 amps")
    assert "little margin" in near[0]


def test_cable_names_and_fuse_for_a_wire() -> None:
    assert wiring.advise("is 12/2 wire ok for 40 amps")[0].startswith("NOT SAFE: 12 AWG")
    assert "no larger than 15 A" in wiring.advise("what size fuse for 14 gauge wire?")[0]
