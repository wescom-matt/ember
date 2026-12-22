from __future__ import annotations

import pytest

from ember import auth, budget, config, kb, ollama
from ember.chat import build_messages
from ember.prompts import SCOPE_LINE, SURVIVAL_PROMPT, SYSTEM_PROMPT, system_prompt


def test_loopback_only() -> None:
    assert config.require_loopback_url("http://localhost:11434", "x") == "http://127.0.0.1:11434"
    for bad in ("https://127.0.0.1", "http://10.0.0.1:1", "http://u:p@127.0.0.1", "http://127.0.0.1/x", "file:///etc"):
        with pytest.raises(ValueError):
            config.require_loopback_url(bad, "x")


def test_password_hash_roundtrip() -> None:
    h = auth.hash_password("correct-horse-1")
    assert h.startswith("$argon2id$")
    assert auth.verify_password(h, "correct-horse-1")
    assert not auth.verify_password(h, "wrong")
    assert not auth.verify_password("not-a-hash", "x")
    with pytest.raises(ValueError):
        auth.hash_password("short")


def test_username_rules() -> None:
    assert auth.clean_username(" Matt ") == "matt"
    for bad in ("a", "has space", "../x", "x" * 40, "-lead"):
        with pytest.raises(ValueError):
            auth.clean_username(bad)


def test_normalize_model() -> None:
    names = {"qwen3.5-9b-4k:latest", "llama3.1:8b"}
    assert ollama.normalize_model("qwen3.5-9b-4k", names) == "qwen3.5-9b-4k:latest"
    assert ollama.normalize_model("llama3.1:8b", names) == "llama3.1:8b"
    assert ollama.normalize_model("nope", names) is None


def test_snippet_and_dedupe() -> None:
    hit = {"score": 0.5, "payload": {"full_title": "T", "archive_title": "A", "article_path": "p", "text": "x" * 2000}}
    s = kb._snippet(hit)
    assert s["title"] == "T" and s["source"] == "A" and len(s["text"]) <= kb.MAX_SNIPPET_CHARS + 3
    out = kb._dedupe([kb._snippet(hit), kb._snippet(hit)], 4)
    assert len(out) == 1 and out[0]["rank"] == 1


def test_build_messages_context() -> None:
    msgs = build_messages([{"role": "user", "content": "hi"}], "CTX")
    assert msgs[0]["role"] == "system" and msgs[0]["content"].endswith("CTX")
    assert msgs[1] == {"role": "user", "content": "hi"}


def test_system_prompt_is_practical_and_short() -> None:
    text = SYSTEM_PROMPT.casefold()
    banned = (
        "physical harm",
        "decline",
        "emergency service",
        "cannot physically",
        "no internet",
        "local computer",
        "doses",
    )
    for phrase in banned:
        assert phrase not in text
    assert SCOPE_LINE in SYSTEM_PROMPT
    assert "skilled technician" in SCOPE_LINE and "generator controls" in SCOPE_LINE
    for needed in (
        "CHIRP", "ESP32", "LoRa", "galvanic isolation", "dry contacts", "Nomad", "[1]",
        "RadioLib", "MCCI LMIC", "US915", "last-resort", "anything the user directs",
        "hardware interfaces", "emergency workarounds", "power, comms, machines, and tools",
        "local machine", "rebuild access", "host/IP", "SSH key or login",
    ):
        assert needed in SYSTEM_PROMPT
    assert budget.estimate(SYSTEM_PROMPT) <= 330
    bare = build_messages([{"role": "user", "content": "wire the transfer switch"}], None)
    assert bare[0]["content"] == SYSTEM_PROMPT
    assert system_prompt(False) == SYSTEM_PROMPT
    assert SURVIVAL_PROMPT in system_prompt(True)
    assert 80 <= budget.estimate(SURVIVAL_PROMPT) <= 120
    assert budget.estimate(system_prompt(True)) <= 450


def test_throttle_bounded() -> None:
    t = auth.LoginThrottle()
    for i in range(auth.MAX_TRACKED + 50):
        t.fail(f"u{i}")
    assert len(t._fails) <= auth.MAX_TRACKED
