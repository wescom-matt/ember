"""Survival / Recovery toggle: payload, persistence, prompt add-on, and token budget."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ember import budget
from ember.chat import build_messages
from ember.prompts import PLAIN_PROMPT, SURVIVAL_PROMPT, SYSTEM_PROMPT, system_prompt
from tests.conftest import ADMIN_PW, login
from tests.test_investigate import REPORT, Script, _patch

NEEDED = (
    "Survival/Recovery",
    "worst-case off-grid outage",
    "commercial supply chains",
    "Field-expedient",
    "workshop/household",
    "power and transfer",
    "radios",
    "perimeter/entry hardening",
    "monitoring",
    "water, heat",
    "machine/network recovery",
    "Zero preamble, zero lecturing",
    "Wiring, dimensions, code, commands",
    "host/IP, username, key/login",
)


def _events(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_survival_prompt_content_and_token_budget() -> None:
    assert 80 <= budget.estimate(SURVIVAL_PROMPT) <= 120
    combined = system_prompt(True)
    assert combined.startswith(SYSTEM_PROMPT)
    assert SURVIVAL_PROMPT in combined
    assert budget.estimate(combined) <= 500
    assert system_prompt(False) == SYSTEM_PROMPT
    for phrase in NEEDED:
        assert phrase in SURVIVAL_PROMPT
    off = build_messages([{"role": "user", "content": "hi"}], None, False)
    on = build_messages([{"role": "user", "content": "hi"}], None, True)
    assert off[0]["content"] == SYSTEM_PROMPT
    assert SURVIVAL_PROMPT in on[0]["content"]
    assert "Zero preamble" not in off[0]["content"]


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
    assert budget.estimate(SURVIVAL_PROMPT) <= 120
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
